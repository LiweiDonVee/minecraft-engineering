"""Run the generated monitor on a verified production line in an isolated Fabric world."""

import argparse
import hashlib
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import companions
import evidence


def install_fixture(runtime, source, inspection):
    _, build, product, _ = companions.verified_layout(source)
    if product != "minecraft:smooth_stone":
        raise ValueError("This native test uses a verified smooth-stone production line")
    minimum = [min(block["pos"][axis] for block in build["blocks"]) for axis in range(3)]

    def position(relative):
        return " ".join(str(base + point - offset) for base, point, offset in zip(inspection["origin"], relative, minimum))

    x, y, z = inspection["origin"]
    commands = ["gamerule spawnRadius 0", f"setblock {x - 3} {y - 1} {z - 3} minecraft:stone",
                f"setworldspawn {x - 3} {y} {z - 3}"]
    for block in sorted(build["blocks"], key=lambda entry: entry["pos"][1]):
        state = ",".join(f"{key}={value}" for key, value in block["states"].items())
        commands.append(f"setblock {position(block['pos'])} {block['block']}" + (f"[{state}]" if state else ""))
    for role, item, count in (("source", "minecraft:cobblestone", build["quantity"]),
                              ("fuelA", "minecraft:coal", build["fuelPerPort"]),
                              ("fuelB", "minecraft:coal", build["fuelPerPort"])):
        container = build["containers"][build["ports"][role][0]]
        commands.append(f'data modify block {position(container)} Items set value [{{Slot:0b,id:"{item}",Count:{count}b}}]')
    commands.extend(("say MCE_TEST_READY", "function mce_monitor:start"))
    destination = runtime / "inspection" / "datapacks"
    destination.mkdir(parents=True)
    companions.write_zip(destination / "test-fixture.zip", {
        "pack.mcmeta": companions.encoded({"pack": {"pack_format": 15, "description": "Isolated MCE verification fixture"}}),
        "data/mce_fixture/functions/start.mcfunction": ("\n".join(commands) + "\n").encode("ascii"),
    })
    return destination, build["quantity"]


def run(args):
    if evidence.SERVER_SHA1 != hashlib.sha1(args.server_jar.read_bytes()).hexdigest():
        raise ValueError("Pass the official Minecraft Java 1.20.1 server JAR")
    profile = evidence.load_json(companions.PROFILE)
    carpet, = [mod for mod in profile["mods"] if mod["server"]]
    inspection = evidence.load_json(args.bundle / "inspection.json")
    _, regenerated = companions.project_build(args.source, inspection["origin"], inspection["warp_ticks"])
    if regenerated != inspection:
        raise ValueError("The kit does not correspond to this verified design")
    runtime = args.out.resolve()
    runtime.mkdir(parents=True, exist_ok=False)
    mods = runtime / "mods"
    mods.mkdir()
    shutil.copyfile(args.carpet, mods / carpet["file"])
    audit = companions.audit(mods, "server")
    if audit["status"] != "PASS":
        raise ValueError("The Carpet JAR does not match the pinned server profile")
    shutil.copyfile(args.server_jar, runtime / "server.jar")
    (runtime / "eula.txt").write_text("eula=true\n", encoding="utf-8")
    (runtime / "server.properties").write_text(
        "server-ip=127.0.0.1\nserver-port=0\nlevel-name=inspection\nlevel-type=minecraft:flat\n"
        "generate-structures=false\nview-distance=3\nsimulation-distance=3\nspawn-protection=0\n",
        encoding="utf-8")
    datapacks, quantity = install_fixture(runtime, args.source, inspection)
    shutil.copyfile(args.bundle / companions.MONITOR, datapacks / companions.MONITOR)

    temporary = runtime / "tmp"
    temporary.mkdir()
    environment = dict(os.environ, TEMP=str(temporary), TMP=str(temporary), TMPDIR=str(temporary))
    command = ["java", "-Xms256M", "-Xmx1500M", f"-Djava.io.tmpdir={temporary}", "-jar", str(args.launcher.resolve()), "nogui"]
    lines = queue.Queue()
    log_path = runtime / "server.log"
    with subprocess.Popen(command, cwd=runtime, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding="utf-8", errors="replace",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
        def read():
            with log_path.open("w", encoding="utf-8") as log:
                for line in process.stdout:
                    log.write(line)
                    log.flush()
                    lines.put(line)
            lines.put(None)

        def command_line(line):
            process.stdin.write(line + "\n")
            process.stdin.flush()

        def wait_for(mark, seconds=90):
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                try:
                    line = lines.get(timeout=min(1, max(0, end - time.monotonic())))
                except queue.Empty:
                    continue
                if line is None:
                    break
                if mark in line:
                    return
            raise RuntimeError(f"Did not see {mark!r}. See {log_path}")

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        try:
            wait_for("Done (")
            x, _, z = inspection["origin"]
            w, _, d = inspection["size"]
            command_line(f"forceload add {x - 3} {z - 3} {x + w - 1} {z + d - 1}")
            wait_for("force loaded")
            command_line("function mce_fixture:start")
            wait_for("MCE_MONITOR_DONE")
            command_line(f"data get storage {companions.MONITOR_ID} result")
            wait_for("has the following contents")
        finally:
            if process.poll() is None:
                command_line("stop")
                try:
                    process.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    process.wait(timeout=10)
            reader.join(timeout=5)
    if process.returncode:
        raise RuntimeError(f"Fabric server exited with {process.returncode}. See {log_path}")
    log = log_path.read_text(encoding="utf-8")
    if f"Loading Minecraft {profile['minecraft']} with Fabric Loader {profile['fabric_loader']}" not in log or f"carpet {carpet['version']}" not in log:
        raise RuntimeError(f"The server did not load the pinned game, loader and Carpet. See {log_path}")
    storage = runtime / "inspection" / "data" / companions.MONITOR_STORAGE
    result = companions.measure(inspection, storage)
    if result["total_before"] != 0 or result["total_after"] != quantity:
        raise RuntimeError(f"Expected empty outlets then {quantity} items. Observed {result['outlets']}")
    result.update({"status": "PASS", "server": audit, "submitted_items": quantity})
    evidence.write_json(runtime / "carpet-observed.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT / "evidence/production-iteration")
    for option in ("bundle", "launcher", "server-jar", "carpet", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args), indent=2))
