"""Build a pinned client pack and game inspection tools from a verified MCE layout."""

import hashlib
import json
from pathlib import Path
from struct import error as NbtError
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile, ZipInfo

import evidence
import iron_farm
import litematic
import production_iteration
import production_line


PROFILE = Path(__file__).resolve().parent / "rule-packs" / "vanilla-java-1.20.1" / "companions.json"
PACK = "mce-companions-1.20.1.mrpack"
PACKS = {"tweakeroo": PACK, "freecam": "mce-companions-freecam-1.20.1.mrpack"}
MONITOR = "mce-carpet-monitor.zip"
SCHEMATIC = "mce-selected.litematic"
MONITOR_STORAGE = "command_storage_mce_monitor.dat"
MONITOR_ID = "mce_monitor:sample"


def profile_for(camera):
    profile = evidence.load_json(PROFILE)
    profile["mods"] = [mod for mod in profile["mods"] if mod.get("camera", camera) == camera]
    return profile


def verified_layout(directory):
    if (directory / production_iteration.CHECKPOINT).is_file():
        report = production_iteration.review(directory)
        name = report["incumbent"]
        if name is None:
            raise ValueError("The iteration has no verified incumbent")
        build, _ = production_iteration.variant(report["order"], name)
        proof = report["measurements"][name]["evidence"]
        return directory / "incumbent.litematic", build, "minecraft:smooth_stone", directory / proof / "game.jsonl"
    fixture = evidence.load_json(directory / "fixture.json")
    if fixture.get("name") == production_line.CASE:
        plan = evidence.load_json(directory / "layout-result.json")
        if (fixture, plan) != production_line.prepare(production_line.CASE, fixture["order"]) or not plan["selected"]:
            raise ValueError("The recorded production plan does not match the registered design")
        _, rows, checks = production_line.read_native(directory)
        trial_checks, _ = production_line.measure(fixture, plan, rows)
        if not all(checks.values()) or not all(trial_checks.values()):
            raise ValueError("The production layout did not pass native verification")
        return directory / production_line.BLUEPRINT, fixture, "minecraft:smooth_stone", directory / "game.jsonl"
    if fixture.get("name") == "iron-farm":
        report = iron_farm.assess(directory, write_report=False)
        if report["status"] != "PASS" or not report["recommended"]:
            raise ValueError("The iron farm has no verified recommendation")
        return (directory / "recommended.litematic", fixture["specimens"][report["recommended"]],
                "minecraft:iron_ingot", directory / "game.jsonl")
    raise ValueError("Select a verified production layout, production iteration, or iron farm")


def project_build(directory, origin, ticks):
    if type(ticks) is not int or not 1 <= ticks <= 72_000:
        raise ValueError("A Carpet monitoring window must be between 1 and 72000 game ticks")
    schematic, build, product, trace = verified_layout(directory)
    blocks = build["blocks"]
    minimum = [min(block["pos"][i] for block in blocks) for i in range(3)]
    size = [max(block["pos"][i] for block in blocks) - minimum[i] + 1 for i in range(3)]
    if not -64 <= origin[1] <= 320 - size[1] or any(not -29_999_984 <= origin[i] <= 29_999_985 - size[i] for i in (0, 2)):
        raise ValueError("The schematic envelope does not fit in the Java 1.20.1 Overworld")

    packed = litematic.load(schematic)
    if packed["MinecraftDataVersion"] != 3465 or len(packed["Regions"]) != 1:
        raise ValueError("Expected the project’s single-region Java 1.20.1 schematic")
    region, = packed["Regions"].values()
    dimensions = dict(zip("xyz", size))
    if region["Position"] != dict.fromkeys("xyz", 0) or region["Size"] != dimensions or packed["Metadata"]["EnclosingSize"] != dimensions:
        raise ValueError("The projection origin or region orientation differs from the verified layout")
    if any(region.get(tag) for tag in ("Entities", "TileEntities", "PendingBlockTicks", "PendingFluidTicks")):
        raise ValueError("The projection contains additional game state outside the verified build")
    expected = {(tuple(value - offset for value, offset in zip(block["pos"], minimum)), block["block"],
                 tuple(sorted(block["states"].items()))) for block in blocks}
    actual = {(tuple(block["pos"]), block["block"], tuple(sorted(block["states"].items()))) for block in litematic.unpack_region(region)}
    if expected != actual or packed["Metadata"]["TotalBlocks"] != len(blocks):
        raise ValueError("The projection differs from the native-verified coordinates or block states")

    def world(position):
        return [point - offset + placed for point, offset, placed in zip(position, minimum, origin)]

    if "ports" in build:
        ports = {role: [world(build["containers"][node]) for node in nodes] for role, nodes in build["ports"].items()}
        controls = [world(channel["leverPos"]) for channel in build["channels"]]
    else:
        ports = {"output": [world(position) for position in build["outlets"]]}
        controls = [world(build["clock"]), world(build["shutter"])]
    waypoints = []
    overview = [origin[0] + size[0] / 2, origin[1] + size[1] + 2.0, origin[2] - 4.5]
    waypoints.append({"role": "overview", "camera": overview})
    for role, positions in {**ports, "control": controls}.items():
        # One station per role is enough to find both halves of a double chest.
        x, y, z = positions[0]
        waypoints.append({"role": role, "target": [x, y, z], "camera": [x + 0.5, y + 0.5, origin[2] - 2.5]})
    for waypoint in waypoints:
        waypoint["command"] = "/fctp " + " ".join(f"{coordinate:.1f}" for coordinate in waypoint["camera"])
    inspection = {"profile": evidence.load_json(PROFILE)["id"], "dimension": "minecraft:overworld", "origin": list(origin),
                  "size": size, "blocks": len(blocks), "schematic": SCHEMATIC, "source_sha256": evidence.sha256(trace),
                  "schematic_sha256": evidence.sha256(schematic), "output_item": product, "warp_ticks": ticks,
                  "output_blocks": ports["output"], "waypoints": waypoints}
    return schematic.read_bytes(), inspection


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def write_zip(path, members):
    with ZipFile(path, "x", compression=ZIP_DEFLATED) as archive:
        for name, payload in sorted(members.items()):
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, payload, compress_type=ZIP_DEFLATED)


def monitoring_files(inspection):
    prefix = "data/mce_monitor/functions/"

    def snapshot(phase):
        target = f"storage {MONITOR_ID} result.{phase}"
        commands = [f"execute store result {target}.tick long 1 run time query gametime"]
        for index, (x, y, z) in enumerate(inspection["output_blocks"]):
            commands.append(f"data modify {target}.outlet{index} set from block {x} {y} {z} Items")
        return commands

    binding = hashlib.sha256(encoded(inspection)).hexdigest()
    ticks = inspection["warp_ticks"]
    reset = f'data modify storage {MONITOR_ID} result set value {{plan:"{binding}",before:{{}},after:{{}}}}'
    start = [reset, *snapshot("before"), "say MCE_MONITOR_BEGIN", f"tick warp {ticks} function mce_monitor:finish"]
    finish = [*snapshot("after"), f"data modify storage {MONITOR_ID} result.complete set value 1b", "say MCE_MONITOR_DONE"]
    return {"pack.mcmeta": encoded({"pack": {"pack_format": 15, "description": "MCE Carpet outlet monitoring"}}),
            prefix + "start.mcfunction": ("\n".join(start) + "\n").encode("ascii"),
            prefix + "finish.mcfunction": ("\n".join(finish) + "\n").encode("ascii")}


def measure(inspection, storage):
    """Read the before/after snapshot from saved Java command storage."""
    if not isinstance(inspection, dict) or not inspection.get("output_blocks") or not isinstance(inspection.get("warp_ticks"), int):
        raise ValueError("Pass the inspection.json from the matching companion kit")
    try:
        root = litematic.load(storage)
        result = root["data"]["contents"]["sample"]["result"]
    except (OSError, KeyError, TypeError, NbtError, EOFError) as error:
        raise ValueError("No readable MCE snapshot in Java command storage") from error
    binding = hashlib.sha256(encoded(inspection)).hexdigest()
    if not isinstance(result, dict) or root.get("DataVersion") != 3465 or result.get("plan") != binding or result.get("complete") != 1:
        raise ValueError("The measurement is incomplete or belongs to another kit or game version")

    def snapshot(phase):
        row = result.get(phase)
        if not isinstance(row, dict):
            raise ValueError(f"Missing inventory snapshot for {phase}")
        tick = row.get("tick")
        if type(tick) is not int or not 0 <= tick < 2_147_483_647:
            raise ValueError(f"Missing or invalid game time for {phase}")
        totals = []
        for index, position in enumerate(inspection["output_blocks"]):
            stacks = row.get(f"outlet{index}")
            if not isinstance(stacks, list) or any(not isinstance(stack, dict) or not isinstance(stack.get("id"), str)
                                                   or type(stack.get("Count")) is not int or stack["Count"] < 1
                                                   for stack in stacks):
                raise ValueError(f"Missing or invalid output inventory for {phase} at {position}")
            totals.append(sum(stack["Count"] for stack in stacks if stack["id"] == inspection["output_item"]))
        return tick, totals

    begin, before = snapshot("before")
    end, after = snapshot("after")
    elapsed = (end - begin) % 2_147_483_647
    requested = inspection["warp_ticks"]
    if elapsed not in (requested, requested + 1):
        raise ValueError(f"Expected a {requested}-tick Carpet warp, observed {elapsed} game ticks")
    outlets = [{"position": position, "before": first, "after": last, "delta": last - first}
               for position, first, last in zip(inspection["output_blocks"], before, after)]
    return {"status": "MEASURED", "profile": inspection["profile"], "dimension": inspection["dimension"],
            "plan_sha256": binding, "storage_sha256": evidence.sha256(storage), "item": inspection["output_item"],
            "begin_tick": begin, "end_tick": end, "elapsed_ticks": elapsed, "requested_ticks": requested,
            "total_before": sum(before), "total_after": sum(after), "total_delta": sum(after) - sum(before),
            "outlets": outlets}


def instructions(inspection, camera):
    x, y, z = inspection["origin"]
    lines = ["# MCE 工程巡检", "", "Minecraft Java 1.20.1 · Fabric · JDK 17", "",
             f"1. 在主世界用 Litematica 加载投影 `{SCHEMATIC}`，保持原朝向，把放置原点设为 `({x}, {y}, {z})`。"]
    if camera == "tweakeroo":
        lines += ["2. 在 Tweakeroo 的 Tweaks 页打开 `tweakFreeCamera`，或给它绑定切换键。本实例已启用 TweakerMore 的相机命令。",
                  "3. 让角色走近装置以加载区块，再在聊天框执行站位命令。用 MiniHUD 的坐标显示核对相机位置，转动视角对准测点。", "",
                  "| 检查位置 | 相机命令 | 方块坐标 |"]
    else:
        lines += ["2. 让角色走近装置以加载区块。按 Freecam 的开关键（默认 F4）进入自由相机。",
                  "3. 手动飞到下列坐标，用 MiniHUD 的坐标显示核对位置。常用视角可另存为 Freecam 三脚架。", "",
                  "| 检查位置 | 相机坐标 | 方块坐标 |"]
    lines.append("| --- | --- | --- |")
    for point in inspection["waypoints"]:
        position = point["command"] if camera == "tweakeroo" else ", ".join(f"{value:.1f}" for value in point["camera"])
        lines.append(f"| {point['role']} | `{position}` | {', '.join(map(str, point.get('target', [])))} |")
    lines += ["", f"在相同原点建好装置后，将 `{MONITOR}` 放进独立测试世界的 `datapacks/`。在 Carpet 环境启用后，",
              "用有权限的控制台执行 `execute in minecraft:overworld run function mce_monitor:start`。",
              "让装置区块在测量期间持续加载，并暂停从出货容器提取物品。看到 `MCE_MONITOR_DONE` 后执行 `save-all flush`。",
              f"用 `python mce.py companions measure inspection.json <世界目录>/data/{MONITOR_STORAGE}` 读取净增量。"]
    return "\n".join(lines) + "\n"


def bundle(directory, source, origin, ticks, camera="tweakeroo"):
    profile = profile_for(camera)
    schematic, inspection = project_build(source, origin, ticks)
    mods = [{"path": "mods/" + mod["file"], "hashes": mod["hashes"], "downloads": [mod["download"]], "fileSize": mod["size"],
             "env": {"client": "required", "server": "required" if mod["server"] else "unsupported"}} for mod in profile["mods"]]
    title = "Tweakeroo" if camera == "tweakeroo" else "Freecam"
    index = {"formatVersion": 1, "game": "minecraft", "versionId": f"mce-0.2.0-1.20.1-{camera}",
             "name": f"MCE Companion 1.20.1 ({title})",
             "dependencies": {"minecraft": profile["minecraft"], "fabric-loader": profile["fabric_loader"]}, "files": mods}
    guide = instructions(inspection, camera).encode("utf-8")
    write_zip(directory / MONITOR, monitoring_files(inspection))
    info = encoded(inspection)
    members = {"modrinth.index.json": encoded(index), f"client-overrides/schematics/{SCHEMATIC}": schematic,
               "overrides/mce/inspection.json": info, "overrides/mce/巡检指南.md": guide,
               f"overrides/mce/{MONITOR}": (directory / MONITOR).read_bytes()}
    if camera == "tweakeroo":
        members["client-overrides/config/tweakermore.json"] = encoded({"Generic": {"freecamTeleportCommand": True}})
    write_zip(directory / PACKS[camera], members)
    (directory / "inspection.json").write_bytes(info)
    (directory / "巡检指南.md").write_bytes(guide)
    return inspection


def audit(directory, side, camera="tweakeroo"):
    profile = evidence.load_json(PROFILE)
    observed = {}
    unreadable = []
    for file in sorted(directory.glob("*.jar")):
        try:
            with ZipFile(file) as jar:
                mod = json.loads(jar.read("fabric.mod.json"))
            observed.setdefault(mod["id"], []).append((file, mod["version"]))
        except (BadZipFile, KeyError, TypeError, ValueError):
            unreadable.append(file.name)
    expected = {mod["id"]: mod for mod in profile["mods"]
                if mod["server"] or (side == "client" and mod.get("camera", camera) == camera)}
    checks = {}
    for identifier, mod in expected.items():
        found = observed.get(identifier, [])
        if len(found) != 1:
            checks[identifier] = "MISSING" if not found else "DUPLICATE"
        else:
            file, version = found[0]
            checks[identifier] = ("MATCH" if version == mod["version"] and file.stat().st_size == mod["size"]
                                  and hashlib.sha512(file.read_bytes()).hexdigest() == mod["hashes"]["sha512"] else "DIFFERENT")
    wrong_side = sorted({mod["id"] for mod in profile["mods"] if not mod["server"]} & set(observed)) if side == "server" else []
    other_camera = sorted({mod["id"] for mod in profile["mods"] if mod.get("camera", camera) != camera} & set(observed))
    status = "PASS" if all(value == "MATCH" for value in checks.values()) and not wrong_side and not other_camera else "FAIL"
    report = {"status": status, "profile": profile["id"], "side": side, "pins": checks, "wrong_side": wrong_side,
              "extra_ids": sorted(set(observed) - expected.keys() - set(wrong_side) - set(other_camera)), "unrecognized_files": unreadable}
    if side == "client":
        report.update({"camera": camera, "other_camera": other_camera})
    return report
