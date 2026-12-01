"""Existing redstone cases and their Fabric GameTest adapter."""

import os
import shutil
import subprocess
import uuid
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory

import board
import evidence
import layout
import protocol
import unsat


ROOT = Path(__file__).resolve().parent
ADAPTER = ROOT / "adapter"
HOLDOUT = ROOT / "holdout-layout.json"
CASES = ("manual", "holdout")


def prepare(case):
    if case == "manual":
        routes = board.manual_routes()
        result = {"method": "hand-wired", "routes": routes}
        physical = board.realize(routes)
    else:
        spec = evidence.load_json(HOLDOUT)
        result = layout.solve(spec)
        if result["status"] != "SAT":
            raise ValueError("Holdout has no layout")
        forbidden = set(map(tuple, spec["keepout"]))
        result["manual_routes_blocked"] = [
            net for net, route in board.manual_routes().items() if forbidden.intersection(route)
        ]
        physical = layout.realize_solution(result)
    ports = {name: points[0] for name, points in result["routes"].items()}
    return physical.fixture(case, ports, protocol.schedule()), result


def gradle_command(gradle):
    executable = gradle or os.environ.get("MCE_GRADLE")
    if executable:
        if Path(executable).exists():
            executable = str(Path(executable).resolve())
        return [executable]
    if os.name == "nt":
        return [str(ADAPTER / "gradlew.bat")]
    return ["bash", str(ADAPTER / "gradlew")]


def run_game_test(directory, *, gradle, offline, profile_mods=None, datapack=None, temporary_world=False):
    base = (ADAPTER / "build" / "gametest-runs").resolve()
    base.relative_to(ADAPTER.resolve())
    base.mkdir(parents=True, exist_ok=True)
    context = TemporaryDirectory(dir=base, prefix="iteration-") if temporary_world else nullcontext(base / uuid.uuid4().hex)
    with context as working_directory:
        runtime = Path(working_directory).resolve()
        runtime.relative_to(base)
        runtime.mkdir(exist_ok=temporary_world)
        run_in_world(directory, runtime, gradle, offline, profile_mods, datapack)
        if temporary_world:
            removed_bytes = sum(path.stat().st_size for path in runtime.rglob("*") if path.is_file())
    if temporary_world:
        evidence.write_json(directory / "temporary-world.json", {"removed": not runtime.exists(), "file_bytes": removed_bytes})
    return runtime


def run_in_world(directory, runtime, gradle, offline, profile_mods, datapack):
    # Fabric GameTest 1.20.1 keeps inventories in the saved world directory.
    (runtime / "server.properties").write_text("level-name=world\n", encoding="utf-8")
    if datapack is not None:
        packs = runtime / "world" / "datapacks"
        packs.mkdir(parents=True)
        shutil.copyfile(datapack, packs / datapack.name)
    env = {**os.environ,
           "MCE_FIXTURE": str(directory / "fixture.json"),
           "MCE_TRACE": str(directory / "game.jsonl"),
           "MCE_RUN_DIR": runtime.relative_to(ADAPTER.resolve()).as_posix()}
    env.pop("MCE_PROFILE_MODS", None)
    if profile_mods is not None:
        env["MCE_PROFILE_MODS"] = str(profile_mods)
    command = [*gradle_command(gradle), "--console=plain"]
    if offline:
        command.append("--offline")
    with (directory / "gametest.log").open("wb") as log:
        completed = subprocess.run([*command, "runGameTest"], cwd=ADAPTER, env=env,
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                   timeout=900, check=False)
    native_report = runtime / "reports" / "gametest.xml"
    if native_report.is_file():
        shutil.copyfile(native_report, directory / "gametest.xml")
    if completed.returncode:
        raise RuntimeError(f"GameTest exited {completed.returncode}. See {directory / 'gametest.log'}")


def validate(directory, *, gradle, offline):
    run_game_test(directory, gradle=gradle, offline=offline)
    return assess(directory)


def assess(directory):
    return evidence.assess(directory)


def summarize(report):
    return {"status": report["status"], "profile_sha256": report["profile_sha256"],
            "continuous_samples": report["contract"]["continuous_samples"],
            "difference_counts": report["difference_counts"]}


def describe(report, directory=None):
    status = report["status"]
    if directory is None:
        return f"{status} {report['difference_counts']}"
    return f"{status} {report['contract']['continuous_samples']} ticks. {directory}"


def prove():
    manual, _ = prepare("manual")
    closed = unsat.cut_layout(evidence.load_json(HOLDOUT))
    cut_proof = unsat.geometric_certificate(closed)
    enumerator = layout.solve(closed)
    if enumerator["status"] != "UNSAT":
        raise ValueError("Path enumerator disagrees with independent connectivity check")
    return {"history": unsat.combinational_certificate(manual),
            "routing": {"certificate": cut_proof, "solver": enumerator}}
