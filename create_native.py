"""Run the Create press fixture in an isolated, pinned Forge dedicated server."""

import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import evidence


ADAPTER = Path(__file__).resolve().parent / "adapter" / "create-press"
FORGE = "1.20.1-47.4.0"
FORGE_PATH = Path("libraries/net/minecraftforge/forge") / FORGE
SERVER_SRG = Path("libraries/net/minecraft/server/1.20.1-20230612.114412/server-1.20.1-20230612.114412-srg.jar")
ARG_FILE = FORGE_PATH / ("win_args.txt" if os.name == "nt" else "unix_args.txt")


def digest(path, algorithm):
    return hashlib.new(algorithm, path.read_bytes()).hexdigest()


def link_or_copy(source, target):
    try:
        os.link(source, target)
    except OSError:
        shutil.copy2(source, target)


def build_probe(install, create_jar, directory):
    build = directory / "probe-build"
    classes = build / "classes"
    classes.mkdir(parents=True)
    runtime = install / FORGE_PATH
    classpath = [runtime / f"forge-{FORGE}-server.jar", install / SERVER_SRG,
                 runtime / f"forge-{FORGE}-universal.jar", create_jar]
    with ZipFile(create_jar) as source:
        for name in source.namelist():
            if name.startswith("META-INF/jarjar/") and name.endswith(".jar"):
                target = build / Path(name).name
                target.write_bytes(source.read(name))
                classpath.append(target)
    classpath.extend(sorted((install / "libraries").rglob("*.jar")))
    argfile = build / "javac.args"
    paths = os.pathsep.join(path.as_posix() for path in dict.fromkeys(classpath))
    argfile.write_text(f'--release 17 -proc:none -encoding UTF-8\n-classpath "{paths}"\n'
                       f'-d "{classes.as_posix()}"\n"{(ADAPTER / "ForgePressProbe.java").as_posix()}"\n', encoding="utf-8")
    with (directory / "probe-compile.log").open("wb") as log:
        compiled = subprocess.run(["javac", "@" + str(argfile)], stdout=log, stderr=subprocess.STDOUT, timeout=90)
    if compiled.returncode:
        raise RuntimeError("Forge press probe compilation failed. See probe-compile.log")
    jar = build / "mce-create-probe.jar"
    with ZipFile(jar, "w", ZIP_DEFLATED) as output:
        output.write(ADAPTER / "mods.toml", "META-INF/mods.toml")
        for path in sorted(classes.rglob("*.class")):
            output.write(path, path.relative_to(classes).as_posix())
    return jar


def run(directory, install, profile):
    install = install.resolve()
    create_jar = install / "mods" / profile["create"]["artifact"]
    universal = install / FORGE_PATH / f"forge-{FORGE}-universal.jar"
    patched = install / FORGE_PATH / f"forge-{FORGE}-server.jar"
    if digest(universal, "sha1") != profile["loader"]["universal_jar_sha1"]:
        raise ValueError("Forge universal JAR does not match the pinned profile")
    if digest(create_jar, "sha512") != profile["create"]["artifact_sha512"]:
        raise ValueError("Create release JAR does not match the pinned profile")
    file_hashes = {"server_srg_sha1": digest(install / SERVER_SRG, "sha1"),
                   "patched_server_sha1": digest(patched, "sha1"),
                   "launch_args_sha256": digest(install / ARG_FILE, "sha256")}
    probe = build_probe(install, create_jar, directory)
    runtime = directory / "native-server"
    shutil.copytree(install / "libraries", runtime / "libraries", copy_function=link_or_copy)
    mods = runtime / "mods"
    mods.mkdir()
    shutil.copy2(create_jar, mods / create_jar.name)
    shutil.copy2(probe, mods / probe.name)
    (runtime / "eula.txt").write_text("eula=true\n", encoding="utf-8")
    (runtime / "server.properties").write_text(
        "server-ip=127.0.0.1\nserver-port=0\nlevel-name=probe-world\nlevel-type=minecraft:flat\n"
        "generate-structures=false\nview-distance=3\nsimulation-distance=3\n", encoding="utf-8")
    log = directory / "server.log"
    trace = directory / "game.jsonl"
    error = directory / "probe-error.txt"
    command = ["java", "-Xms256m", "-Xmx2g", f"-Dmce.create.fixture={directory / 'fixture.json'}",
               f"-Dmce.create.trace={trace}", "@" + ARG_FILE.as_posix(), "nogui"]
    with log.open("wb") as stream, subprocess.Popen(
        command, cwd=runtime, stdin=subprocess.PIPE, stdout=stream, stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as process:
        try:
            deadline = time.monotonic() + 160
            while process.poll() is None and time.monotonic() < deadline and not (trace.is_file() or error.is_file()):
                time.sleep(0.2)
            if error.is_file():
                raise RuntimeError(error.read_text(encoding="utf-8"))
            if not trace.is_file():
                raise RuntimeError("Forge did not complete the fixture. See server.log")
        finally:
            if process.poll() is None:
                try:
                    process.stdin.write(b"stop\n")
                    process.stdin.flush()
                    process.wait(timeout=30)
                except (OSError, subprocess.TimeoutExpired):
                    process.terminate()
                    process.wait(timeout=15)
    output = log.read_text(encoding="utf-8", errors="replace")
    if process.returncode or "Done (" not in output or "MCE_CREATE_PROBE completed " not in output:
        raise RuntimeError("The dedicated-server lifecycle did not reach a clean fixture completion. See server.log")
    config = runtime / "probe-world" / "serverconfig" / "create-server.toml"
    if config.is_file():
        shutil.copy2(config, directory / "create-server.toml")
    evidence.write_json(directory / "native-runtime.json", {
        **file_hashes, "forge_universal_sha1": digest(universal, "sha1"), "create_sha512": digest(create_jar, "sha512"),
        "probe_jar_sha256": evidence.sha256(probe), "probe_source_sha256": evidence.sha256(ADAPTER / "ForgePressProbe.java"),
        "config_sha256": evidence.sha256(directory / "create-server.toml") if config.is_file() else None,
        "fixture_sha256": evidence.sha256(directory / "fixture.json"), "trace_sha256": evidence.sha256(trace),
    })


def placed_as_specified(placements, observed):
    if set(observed) != {placement["id"] for placement in placements}:
        return False
    for placement in placements:
        prefix = f"Block{{{placement['block']}}}"
        state = observed[placement["id"]]
        if not state.startswith(prefix):
            return False
        suffix = state[len(prefix):].strip("[]")
        properties = dict(entry.split("=", 1) for entry in suffix.split(",") if entry)
        if any(properties.get(key) != value for key, value in placement["state"].items()):
            return False
    return True


def inventory(sample):
    items = {}
    for stack in sample["inventory"]:
        if stack["count"]:
            items[stack["item"]] = items.get(stack["item"], 0) + stack["count"]
    return items


def mechanical(sample, trial, drive):
    shafts = sample["shafts"]
    if shafts.keys() != trial["members"].keys() or shafts[drive]["network"] is None:
        return False
    network = shafts[drive]["network"]
    if (network["capacitySu"], network["loadSu"], network["size"]) != (
            trial["capacity_su"], trial["load_su"], len(trial["source_component"])):
        return False
    for name, model in trial["members"].items():
        observed = shafts[name]
        connected = name in trial["source_component"]
        overloaded = connected and trial["state"] == "OVERSTRESSED"
        actual_net = observed["network"]
        if (abs(observed["theoreticalRpm"]), abs(observed["effectiveRpm"]), observed["overstressed"]) != (
                model["theoretical_abs_rpm"], model["effective_abs_rpm"], overloaded):
            return False
        if connected and actual_net != network or not connected and actual_net is not None:
            return False
    return True


def assess(directory, fixture, layout, profile):
    """Verify the game readback against the model and a single-item pressing contract."""
    path = directory / "game.jsonl"
    metadata = directory / "native-runtime.json"
    if not path.is_file() or not metadata.is_file():
        incomplete = directory / "native-incomplete.json"
        if incomplete.is_file():
            return evidence.load_json(incomplete)
        return None
    runtime = evidence.load_json(metadata)
    rows = [json.loads(line) for line in path.read_bytes().splitlines()]
    header, = [row for row in rows if row["type"] == "header"]
    mods = profile["create"]["bundled_libraries"]
    expected_mods = {"minecraft": profile["minecraft"], "forge": profile["loader"]["version"],
                     "create": profile["create"]["version"], "mce_create_probe": "0.1.0",
                     "flywheel": mods["flywheel-forge-1.20.1"], "ponder": mods["Ponder-Forge-1.20.1"],
                     "mixinextras": mods["mixinextras-forge"]}
    config = directory / "create-server.toml"
    checks = {
        "fixture_binding": (header["design"] == fixture["name"] and header["profileId"] == fixture["profile_id"]
                            and header["fixtureSha256"] == runtime["fixture_sha256"] == evidence.sha256(directory / "fixture.json")),
        "record_binding": runtime["trace_sha256"] == evidence.sha256(path),
        "server_profile": (header["mods"] == expected_mods and header["javaMajor"] == str(profile["java_major"])
                           and header["disableStress"] is profile["config"]["disable_stress"]
                           and runtime["forge_universal_sha1"] == profile["loader"]["universal_jar_sha1"]
                           and runtime["create_sha512"] == profile["create"]["artifact_sha512"]
                           and config.is_file() and runtime["config_sha256"] == evidence.sha256(config)),
        "stimulus": (header["source"] == "HandCrankBlockEntity.turn(false)" and header["turnIntervalGt"] == 4
                     and (header["switchTick"], header["inputTick"], header["lastTick"]) == (32, 64, 220)),
    }
    trials = {}
    source = fixture["shaft_source"]["id"]
    product = fixture["work"]["intended_output"]
    for mode, expected in layout["trials"].items():
        entries = [row for row in rows if row.get("mode") == mode]
        states, = [row for row in entries if row["type"] == "placements"]
        feed, = [row for row in entries if row["type"] == "input"]
        samples = [row for row in entries if row["type"] == "sample"]
        checks[f"placement:{mode}"] = placed_as_specified(fixture["placements"], states["states"])
        checks[f"ticks:{mode}"] = ([row["tick"] for row in samples] == list(range(header["lastTick"] + 1))
                                  and all(row["worldTick"] == samples[0]["worldTick"] + row["tick"] for row in samples))
        start = header["inputTick"]
        before_switch = samples[header["switchTick"] - 1]
        stable = samples[start:]
        powered = expected["stop_signal"] > 0
        checks[f"clutch:{mode}"] = ("powered=false" in before_switch["clutchState"]
                                     and "powered=false" in before_switch["leverState"]
                                     and mechanical(before_switch, layout["trials"]["run"], source)
                                     and all(f"powered={str(powered).lower()}" in row["clutchState"]
                                             and f"powered={str(powered).lower()}" in row["leverState"] for row in stable))
        checks[f"rotation_and_stress:{mode}"] = all(mechanical(row, expected, source) for row in stable)
        checks[f"actual_input:{mode}"] = (feed["tick"] == start and feed["recipe"] == fixture["work"]["intended_recipe"]
                                           and (feed["offered"], feed["accepted"], feed["remainder"]) == (1, 1, 0)
                                           and not inventory(samples[start - 1])
                                           and inventory(samples[start]) == {feed["item"]: 1})
        final = samples[-1]
        stocked = inventory(final)
        first_product = next((row["tick"] for row in stable if inventory(row).get(product)), None)
        required = {product if expected["state"] == "DRIVEN" else feed["item"]: 1}
        checks[f"actual_output:{mode}"] = stocked == required and (first_product is not None) == (product in required)
        trials[mode] = {"sample_window_gt": [start, final["tick"]], "origin": states["origin"],
                        "input": feed, "remaining_iron_ingots": stocked.get(feed["item"], 0),
                        "produced_iron_sheets": stocked.get(product, 0), "first_product_tick": first_product,
                        "shafts": final["shafts"], "clutch_state": final["clutchState"]}
    run_net = trials["run"]["shafts"][source]["network"]
    stop_net = trials["stop"]["shafts"][source]["network"]
    checks["independent_source_networks"] = bool(run_net and stop_net and run_net["id"] != stop_net["id"])
    return {"status": "PASS" if all(checks.values()) else "FAIL", "method": "FORGE_DEDICATED_SERVER",
            "header": header, "runtime": runtime, "checks": checks, "trials": trials}
