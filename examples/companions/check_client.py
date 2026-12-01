"""Exercise the kit with a locally installed official Windows Java 1.20.1 client."""

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[2]
PROBE = Path(__file__).with_name("client-probe")
sys.path.insert(0, str(ROOT))

import companions
import evidence


def client_files(installation, runtime, profile, natives):
    version = profile["minecraft"]
    version_dir = installation / "versions" / version
    metadata = evidence.load_json(version_dir / f"{version}.json")
    client = version_dir / f"{version}.jar"
    if metadata["id"] != version or hashlib.sha1(client.read_bytes()).hexdigest() != metadata["downloads"]["client"]["sha1"]:
        raise ValueError("Use an installed vanilla client with the original 1.20.1 version metadata and JAR")

    libraries = [client]
    for library in metadata["libraries"]:
        rules = library.get("rules", [])
        if rules and not any(rule == {"action": "allow", "os": {"name": "windows"}} for rule in rules):
            continue
        artifact = library.get("downloads", {}).get("artifact", {})
        if "path" in artifact and ":natives-" not in library["name"]:
            libraries.append(installation / "libraries" / artifact["path"])

    loader = profile["fabric_loader"]
    with urlopen(f"https://meta.fabricmc.net/v2/versions/loader/{version}/{loader}/profile/json", timeout=20) as response:
        fabric = json.load(response)
    local = runtime / "loader-libraries"
    local.mkdir()
    for library in fabric["libraries"]:
        group, artifact, revision = library["name"].split(":")
        filename = f"{artifact}-{revision}.jar"
        relative = "/".join((group.replace(".", "/"), artifact, revision, filename))
        installed = installation / "libraries" / relative
        if installed.is_file():
            libraries.append(installed)
        else:
            url = library["url"] + relative
            with urlopen(url, timeout=20) as response:
                payload = response.read()
            with urlopen(url + ".sha1", timeout=20) as response:
                expected = response.read().decode("ascii").split()[0]
            if hashlib.sha1(payload).hexdigest() != expected:
                raise ValueError(f"Fabric library digest differs for {library['name']}")
            installed = local / filename
            installed.write_bytes(payload)
            libraries.append(installed)
    for library in libraries:
        if not library.is_file():
            raise ValueError(f"Complete the vanilla client installation first. Missing {library}")
    natives = natives.resolve() if natives else version_dir / f"{version}-natives"
    if not natives.is_dir():
        raise ValueError(f"Pass --natives for the installed Windows LWJGL DLL directory for {version}")
    return os.pathsep.join(map(str, libraries)), fabric["mainClass"], metadata["assetIndex"]["id"], natives


def install_probe(runtime, classpath, environment):
    classes = runtime / "probe"
    classes.mkdir()
    subprocess.run(["javac", "--release", "17", "-proc:none", "-encoding", "UTF-8", "-classpath", classpath,
                    "-d", str(classes), str(PROBE / "ClientProbe.java"), str(PROBE / "ClientTick.java")], check=True, env=environment)
    resources = {
        "fabric.mod.json": companions.encoded({"schemaVersion": 1, "id": "mce_companion_probe", "version": "0.2.0",
                                               "environment": "client", "mixins": ["mce-companion-probe.mixins.json"]}),
        "mce-companion-probe.mixins.json": companions.encoded({"required": True, "package": "mce.companionprobe.mixin",
                                                              "compatibilityLevel": "JAVA_17", "client": ["ClientTick"],
                                                              "injectors": {"defaultRequire": 1}}),
    }
    resources.update({file.relative_to(classes).as_posix(): file.read_bytes() for file in classes.rglob("*.class")})
    companions.write_zip(runtime / "mods" / "mce-companion-probe.jar", resources)


def run(args):
    if sys.platform != "win32" or platform.machine().lower() not in {"amd64", "x86_64"}:
        raise ValueError("This client replay uses the Windows x64 launcher libraries")
    profile = companions.profile_for(args.camera)
    runtime = args.out.resolve()
    runtime.mkdir(parents=True, exist_ok=False)
    mods = runtime / "mods"
    mods.mkdir()
    for pin in profile["mods"]:
        shutil.copyfile(args.mods / pin["file"], mods / pin["file"])
    if companions.audit(mods, "client", args.camera)["status"] != "PASS":
        raise ValueError("The supplied client JARs differ from the pinned profile")
    kit = {f"client-overrides/schematics/{companions.SCHEMATIC}": f"schematics/{companions.SCHEMATIC}",
           "overrides/mce/inspection.json": "inspection.json"}
    if args.camera == "tweakeroo":
        kit["client-overrides/config/tweakermore.json"] = "config/tweakermore.json"
    with ZipFile(args.pack) as pack:
        index = json.loads(pack.read("modrinth.index.json"))
        if {file["path"]: file["hashes"] for file in index["files"]} != {
                f"mods/{mod['file']}": mod["hashes"] for mod in profile["mods"]}:
            raise ValueError("The declared pack dependencies differ from the selected profile")
        for member, relative in kit.items():
            destination = runtime / relative
            destination.parent.mkdir(exist_ok=True)
            destination.write_bytes(pack.read(member))
    plan = evidence.load_json(runtime / "inspection.json")
    storage = args.server_run / "inspection" / "data" / companions.MONITOR_STORAGE
    companions.measure(plan, storage)
    shutil.copytree(args.server_run / "inspection", runtime / "saves" / "inspection",
                    ignore=shutil.ignore_patterns("session.lock"))
    (runtime / "quickplay").mkdir()
    temporary = runtime / "tmp"
    temporary.mkdir()
    environment = dict(os.environ, TEMP=str(temporary), TMP=str(temporary), TMPDIR=str(temporary))
    (runtime / "options.txt").write_text("renderDistance:5\nsimulationDistance:5\n", encoding="utf-8")

    classpath, entry, assets, native = client_files(args.installation.resolve(), runtime, profile, args.natives)
    install_probe(runtime, classpath, environment)
    receipt = runtime / "client-observed.json"
    command = ["java", "-Xmx2G", f"-Djava.io.tmpdir={temporary}", f"-Djava.library.path={native}", f"-Dorg.lwjgl.librarypath={native}",
               f"-Dmce.companion.inspection={runtime / 'inspection.json'}", f"-Dmce.companion.receipt={receipt}",
               "-cp", classpath, entry, "--username", "MCEProbe", "--version", profile["minecraft"],
               "--gameDir", str(runtime), "--assetsDir", str((args.installation / "assets").resolve()),
               "--assetIndex", assets, "--uuid", "0" * 32, "--accessToken", "0", "--userType", "legacy",
               "--versionType", "release", "--width", "720", "--height", "480",
               "--quickPlayPath", str(runtime / "quickplay" / "log.json"), "--quickPlaySingleplayer", "inspection"]
    log = runtime / "client.log"
    try:
        with log.open("w", encoding="utf-8") as stream:
            subprocess.run(command, cwd=runtime, env=environment, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                           check=True, timeout=110, creationflags=subprocess.CREATE_NO_WINDOW)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(f"Native client did not finish. See {log}") from error
    observation = evidence.load_json(receipt)
    expected = {mod["id"]: mod["version"] for mod in profile["mods"]}
    expected.update({"minecraft": profile["minecraft"], "fabricloader": profile["fabric_loader"]})
    if not observation or observation.get("status") != "PASS" or any(
            observation["mods"].get(identifier) != version for identifier, version in expected.items()):
        raise RuntimeError(f"The native client probe did not pass. See {log} and {receipt}")
    return observation


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("installation", "mods", "pack", "server-run", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--natives", type=Path, help="Override the installed 1.20.1 LWJGL native library directory")
    parser.add_argument("--camera", choices=companions.PACKS, default="tweakeroo")
    print(json.dumps(run(parser.parse_args()), indent=2))
