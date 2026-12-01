"""Java 1.20.1 iron farm geometry and native output benchmark."""

import json
import os
import shutil
import statistics
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import arbiter_case
import evidence
import litematic


CASES = ("iron-farm-screen", "iron-farm")
ROOT = Path(__file__).resolve().parent
GAME_HOUR = 72_000
INTERNAL = {
    "band-slim": (4, -21, False),
    "band-low": (5, -3, False),
    "band-drop": (5, -21, False),
    "band-wide": (6, -21, False),
    "whole-night": (5, -21, True),
    "band-slim-catch": (4, -21, False, "two-row"),
    "band-drop-catch": (5, -21, False, "two-row"),
}
PUBLIC_COST = {
    "jux": {"horizontal_area": 98, "placements": 269, "needs_excavation": False, "material_basis": "published blocks plus minecart"},
    "rays": {"horizontal_area": 30, "placements": 30, "needs_excavation": True,
             "material_basis": "conservative minimum, omitting terrain and perimeter torches; core hardware bounds"},
    "bigbooty": {"horizontal_area": 225, "placements": 299, "needs_excavation": True,
                 "material_basis": "published materials list plus boat, clock filler excluded"},
}


def farm(width, floor, whole_night, collector="one-row"):
    """Give three villagers one shutter and direct golems off one edge into a two-wide chute."""
    blocks = {}

    def put(x, y, z, name="glass", **states):
        blocks[x, y, z] = {"pos": [x, y, z], "block": "minecraft:" + name, "states": states}

    for x in range(-1, 2):
        for z in range(3):
            put(x, 0, z)
            put(x, 4, z)
        put(x, 1, 1, "white_bed", facing="south", part="foot", occupied="false")
        put(x, 1, 2, "white_bed", facing="south", part="head", occupied="false")
    for y in range(1, 4):
        for z in range(3):
            for x in (-2, 2):
                put(x, y, z)
        for x in range(-2, 3):
            for z in (-1, 3):
                put(x, y, z)
    put(0, 2, -1, "oak_trapdoor", facing="north", half="bottom", open="false", powered="false", waterlogged="false")
    put(0, 3, -1, "stone")
    put(0, 0, -2)
    for y in (1, 2):
        put(-1, y, -2)
        put(1, y, -2)
        put(0, y, -3)
    put(0, 3, -2, "stone")

    # The block-state `facing` of a diode points towards its input.
    put(-2, 3, -1, "daylight_detector", inverted=str(whole_night).lower(), power="0")
    put(-1, 3, -1, "comparator", facing="west", mode="subtract", powered="false")
    if not whole_night:
        for x, z in ((-2, -2), (-2, -3), (-1, -3)):
            put(x, 2, z)
            put(x, 3, z, "redstone_wire")
        put(-1, 3, -2, "repeater", facing="north", delay="1", powered="false", locked="false")

    chute = width - 1
    # An open gate stops the water. A recessed pane one block higher keeps a golem
    # away from the edge without intersecting the outermost legal spawn column.
    def rim(x, z, axis):
        put(x, 6, z, "oak_fence_gate", facing=axis, open="true", powered="false", in_wall="false")
        put(x, 7, z, "glass_pane")

    for z in range(-3, 4):
        for x in range(-1, chute):
            put(x, 5, z, "stone")
        put(-1, 6, z, "water", level="0")
        rim(-2, z, "east")
        put(chute + 2, 6, z)
        put(chute + 2, 7, z)
        for y in range(2, 6):
            put(chute + 2, y, z)
            if y < 5:
                put(chute - 1, y, z)
        put(chute, 2, z, "oak_wall_sign", facing="east", waterlogged="false")
        put(chute + 1, 2, z, "oak_wall_sign", facing="west", waterlogged="false")
    for z in (-4, 4):
        for x in range(-2, chute + 3):
            rim(x, z, "south")
        for x in (chute, chute + 1):
            for y in (2, 3, 4, 5):
                put(x, y, z, "glass_pane")

    for z in range(-4, 5):
        for x in (chute - 1, chute + 2):
            for y in range(floor + 1, floor + 4):
                put(x, y, z)
    for x in (chute, chute + 1):
        facing = "east" if x == chute else "west"
        for z in range(-3, 4):
            put(x, floor, z, "stone")
        for z in (-4, 4):
            put(x, floor, z)
            put(x, floor + 1, z, "oak_fence_gate", facing="south", open="true", powered="false", in_wall="false")
            put(x, floor + 2, z, "glass_pane")
        put(x, floor + 3, 4, "oak_wall_sign", facing=facing, waterlogged="false")
        put(x, floor + 1, -3, "water", level="0")
        for z in (2, 3):
            put(x, floor + 2, z, "oak_wall_sign", facing=facing, waterlogged="false")
        put(x, floor + 3, 1, "oak_wall_sign", facing=facing, waterlogged="false")
    put(chute, floor + 3, 3, "lava", level="0")
    put(chute, floor, 3, "hopper", facing="down", enabled="true")
    put(chute + 1, floor, 3, "hopper", facing="west", enabled="true")
    output_z = 3
    if collector == "two-row":
        # The game save put missed iron on the dry ledge at z=4, downstream of the initial pair.
        for x in (chute, chute + 1):
            put(x, floor, 3, "hopper", facing="south", enabled="true")
        put(chute, floor, 4, "hopper", facing="down", enabled="true")
        put(chute + 1, floor, 4, "hopper", facing="west", enabled="true")
        output_z = 4
    outlet = [chute, floor - 1, output_z]
    put(*outlet, "barrel", facing="up", open="false")

    actors = [{"kind": "villager", "pos": [x + 0.5, 1, 0.5]} for x in (-1, 0, 1)]
    actors.append({"kind": "zombie", "pos": [0.5, 1, -1.5]})
    return {"blocks": list(blocks.values()), "actors": actors, "outlets": [outlet], "clock": [-2, 3, -1],
            "shutter": [0, 2, -1], "size": [width + 4, 8 - (floor - 1), 9], "villageGroups": 1}


def specifications(case):
    candidates = INTERNAL if case == "iron-farm-screen" else ("band-drop", "band-slim-catch", "band-drop-catch")
    internal = {name: farm(*INTERNAL[name]) for name in candidates}
    if case == "iron-farm":
        internal.update({
            "jux": {"template": "jux.nbt", "outlets": [[4, 1, 2]], "size": [7, 8, 14], "villageGroups": 1},
            "rays": {"template": "raysworks.nbt", "outlets": [[9, 0, 8], [9, 0, 9]], "size": [20, 22, 20],
                     "villageGroups": 1},
            "bigbooty": {"template": "bigbooty17.litematic", "outlets": [[6, y, z] for y in range(3) for z in (8, 9)],
                         "size": [15, 30, 15], "villageGroups": 3, "resumePressurePlate": [6, 26, 7]},
        })
    return internal


def prepare(case):
    builds = specifications(case)
    metrics = {}
    for name, build in builds.items():
        metrics[name] = {"horizontal_area": build["size"][0] * build["size"][2], "village_groups": build["villageGroups"]}
        if "blocks" in build:
            blocks = Counter(block["block"].split(":", 1)[1] for block in build["blocks"])
            blocks["white_bed"] //= 2
            metrics[name].update({"placements": sum(blocks.values()), "bill_of_materials": dict(sorted(blocks.items())),
                                  "needs_excavation": False, "hopper_iron": 5 * blocks["hopper"],
                                  "material_basis": "generated survival placements"})
        else:
            metrics[name].update(PUBLIC_COST[name])
    repeats = 1 if case == CASES[0] else 2
    trials = []
    for row in range(repeats):
        order = list(builds) if row == 0 else list(reversed(builds))
        for slot, name in enumerate(order):
            trials.append({"id": f"{name}-{row}", "layout": name, "origin": [98 + 64 * slot, 96, 98 + 64 * row]})
    warmup = 0 if case == CASES[0] else 24_000
    fixture = {"name": case, "kind": "iron_farm", "ticks": 7_200 if case == CASES[0] else GAME_HOUR + warmup,
               "measurementStart": warmup,
               "stockEvery": 100 if case == CASES[0] else 600, "startDay": 11_000,
               "trials": trials, "specimens": builds}
    return fixture, {"status": "CANDIDATES", "layouts": metrics, "target_profile": "java-1.20.1"}


PUBLIC = {"jux.nbt": "d25bb7dab9a5c527d553a5c000a8b39533ee97c7d87e7144d8341899ac0b4b26",
          "raysworks.nbt": "89a6f7cc903d08a2d47749a4033d862249d0c08270a00799a3f89f51adb5af4e",
          "bigbooty17.litematic": "21aa9501b93bea21d7fcc3930aa93905e267af8173b58b4f2daa181147d6787a"}


def validate(directory, *, gradle, offline):
    fixture = evidence.load_json(directory / "fixture.json")
    assets = Path(os.environ.get("MCE_IRON_SOURCES", ROOT / "examples" / "iron-farm" / "public"))
    for spec in fixture["specimens"].values():
        if "template" in spec:
            template = spec["template"]
            path = assets / template
            if not path.is_file():
                raise FileNotFoundError(f"Place the author archive {template} in {assets}; see the source manifest.")
            if evidence.sha256(path) != PUBLIC[template]:
                raise ValueError(f"Unexpected source bytes for {template}")
            shutil.copyfile(path, directory / template)
    arbiter_case.run_game_test(directory, gradle=gradle, offline=offline)
    return assess(directory)


def nondominated(results, axes):
    qualified = {name: row for name, row in results.items() if row["operational"]}

    def dominates(a, b):
        return all(a[key] * direction >= b[key] * direction for key, direction in axes) and any(
            a[key] * direction > b[key] * direction for key, direction in axes)

    return {name: [other for other, competing in qualified.items() if other != name and dominates(competing, row)]
            for name, row in qualified.items()}


def assess(directory, *, write_report=True):
    fixture = evidence.load_json(directory / "fixture.json")
    layout = evidence.load_json(directory / "layout-result.json")
    rows = [json.loads(line) for line in (directory / "game.jsonl").read_bytes().splitlines()]
    header, = [row for row in rows if row["type"] == "header"]
    duration = fixture["ticks"]
    window = fixture.get("measurementStart", 0)
    expected_ticks = sorted({*range(0, duration, fixture["stockEvery"]), duration})
    tests = ET.parse(directory / "gametest.xml").findall(".//testcase")
    valid = (header["game"] == "1.20.1" and header["mods"] == evidence.EXPECTED_MODS
             and header["design"] == fixture["name"] and header["daylightCycle"]
             and not header["naturalMobSpawning"] and not header["weatherCycle"]
             and header["fixtureSha256"] == evidence.sha256(directory / "fixture.json")
             and len(tests) == 1 and not any(tests[0].find(tag) is not None for tag in ("failure", "error", "skipped")))
    trials = {}
    for trial in fixture["trials"]:
        records = [row for row in rows if row.get("trial") == trial["id"]]
        stock = [row for row in records if row["type"] == "stock"]
        births = [row for row in records if row["type"] == "birth"]
        asleep = [row for row in records if row["type"] == "sleep"]
        baseline = next(row for row in stock if row["tick"] == window)
        end = stock[-1]
        expected_people = 3 * fixture["specimens"][trial["layout"]]["villageGroups"]
        seen_villagers = {row["villager"] for row in asleep if row["lastSlept"] >= stock[0]["worldTick"]}
        production_births = [row["tick"] for row in births if row["tick"] >= window]
        gaps = [b - a for a, b in zip(production_births, production_births[1:])]
        clock_ok = all(row["worldTick"] - stock[0]["worldTick"] == row["tick"]
                       and row["day"] - stock[0]["day"] == row["tick"] for row in stock)
        valid = valid and clock_ok and [row["tick"] for row in stock] == expected_ticks
        trials[trial["id"]] = {"layout": trial["layout"], "cold_start": stock[0], "initial": baseline, "final": stock[-1],
                               "iron": end["iron"] - baseline["iron"], "births": len(production_births),
                               "max_between_births_gt": max(gaps, default=None),
                               "first_iron_observed_gt": next((row["tick"] for row in stock if row["iron"] > stock[0]["iron"]), None),
                               "operational": (end["iron"] > baseline["iron"] and len(seen_villagers) == expected_people
                                               and all(row["villagers"] == expected_people and row["zombies"] == 1 for row in stock)),
                               "sleep_counts": dict(Counter(row["villager"] for row in asleep)),
                               "first_sleep": next((row["tick"] for row in asleep), None)}
    results = {}
    for kind, stats in layout["layouts"].items():
        measurements = [trial for trial in trials.values() if trial["layout"] == kind]
        counts = [trial["iron"] for trial in measurements]
        results[kind] = {**stats, "counts": counts, "operational": all(trial["operational"] for trial in measurements),
                         "median_iron_per_game_hour": statistics.median(counts) * GAME_HOUR / (duration - window)}
    axes = [("median_iron_per_game_hour", 1), ("horizontal_area", -1), ("placements", -1), ("needs_excavation", -1)]
    dominance = nondominated(results, axes)
    frontier = [name for name, dominators in dominance.items() if not dominators]
    without_excavation = nondominated(results, axes[:-1])
    candidates = [name for name in frontier if name in INTERNAL and name != "whole-night"]
    picked = max(candidates, key=lambda name: (results[name]["median_iron_per_game_hour"],
                                              -results[name]["horizontal_area"], -results[name]["placements"]), default=None)
    result = {"status": "PASS" if valid else "FAIL", "header": header, "layouts": results, "trials": trials,
              "frontier": frontier, "dominated_by": dominance, "dominated_without_excavation_axis": without_excavation,
              "recommended": picked if valid and fixture["name"] == "iron-farm" else None,
              "measurement_ticks": [window, duration],
              "trace_sha256": evidence.sha256(directory / "game.jsonl")}
    if not write_report:
        return result
    if result["recommended"]:
        build = fixture["specimens"][picked]
        minimum = [min(block["pos"][axis] for block in build["blocks"]) for axis in range(3)]
        litematic.export(directory / "recommended.litematic", "MCE dusk-window iron farm", build["blocks"],
                        "Java 1.20.1 dusk-window iron farm; place the four permanent mobs using the sidecar.")
        evidence.write_json(directory / "recommended-sidecar.json", {"layout": picked, "relativeMinimum": minimum,
                            "outlets": build["outlets"], "clock": build["clock"], "shutter": build["shutter"],
                            "actors": build["actors"], "bill_of_materials": results[picked]["bill_of_materials"]})
    evidence.write_json(directory / "report.json", result)
    return result


def summarize(report):
    return {key: report[key] for key in ("status", "layouts", "frontier", "recommended")}


def describe(report, directory=None):
    suffix = f". {directory}" if directory else ""
    counts = {name: data["counts"] for name, data in report["layouts"].items()}
    return f"{report['status']} native iron {counts}{suffix}"
