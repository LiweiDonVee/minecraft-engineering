"""A bounded layout experiment for Ecologics prickly pear production."""

import csv
import hashlib
import io
import json
import shutil
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path
from zipfile import ZipFile

import arbiter_case
import evidence
import litematic


CASES = ("ecologics-pear",)
PACK = Path(__file__).resolve().parent / "rule-packs" / "ecologics-2.2.2"
MODS = arbiter_case.ADAPTER / "build" / "profile-mods" / "ecologics-2.2.2"
VARIANTS = ("lower", "raised", "ring", "roofed")
CYCLES = 16
CONTROL_INTERVAL = 4
NATURAL_TICKS = 1390
NATURAL_SPEED = 512
SETTLE_TICKS = 100


def block(x, y, z, name, **states):
    return {"pos": [x, y, z], "block": f"minecraft:{name}", "states": states}


def specimen(name, fruit_offset):
    crown = [2, 3, 2]
    tip = [2, crown[1] + 1, 2]
    fruit = [2, crown[1] + fruit_offset, 2]
    cutter = [1, 4, 2]
    outlet = [3, 0, 1]
    blocks = [
        block(*outlet, "barrel"), block(2, 0, 2, "glass"), block(2, 1, 2, "sand"),
        block(2, 2, 2, "cactus", age="0"), block(*crown, "cactus", age="0"),
    ]
    glass_cutter = name in ("lower", "raised")
    if glass_cutter:
        blocks.append(block(*cutter, "glass"))
    directions = {(1, 1): "east", (2, 1): "east", (3, 1): "down", (1, 2): "north",
                  (3, 2): "north", (1, 3): "east", (2, 3): "east", (3, 3): "north"}
    heights = (1,) if name == "lower" else (1, 4)
    for height in heights:
        blocks.extend(block(x, height, z, "hopper", facing=facing, enabled="true")
                      for (x, z), facing in directions.items() if [x, height, z] != cutter or not glass_cutter)
    if name != "lower":
        blocks.extend(block(3, y, 1, "hopper", facing="down", enabled="true") for y in (2, 3))
    if name == "roofed":
        blocks.append(block(*fruit, "glass"))
    blocks.extend(block(x, y, z, "glass") for y in (1, 2) for x in range(5) for z in range(5)
                  if x in (0, 4) or z in (0, 4))
    physical = {tuple(entry["pos"]): entry for entry in blocks}
    if len(physical) != len(blocks):
        raise ValueError(f"Overlapping blocks in {name}")
    return {
        "id": name, "blocks": blocks, "mother": [[2, 2, 2], crown], "tip": tip, "fruit": fruit,
        "cutter": cutter, "outlet": outlet,
        "hoppers": [entry["pos"] for entry in blocks if entry["block"] == "minecraft:hopper"],
    }


def prepare(case):
    if case not in CASES:
        raise ValueError(f"Unknown pear farm case {case}")
    rules = evidence.load_json(PACK / "rules.json")
    profile = evidence.load_json(PACK / "profile.json")
    variants = [specimen(name, rules["fruit"]["planting_cell_above_second_cactus"]) for name in VARIANTS]
    fixture = {"name": case, "kind": "ecologics_pear", "fruitBlock": rules["fruit"]["block"],
               "fruitItem": rules["fruit"]["item"], "profile": profile["id"], "specimens": variants,
               "rulePackSha256": evidence.sha256(PACK / "rules.json"),
               "controlledCycles": CYCLES, "growthHits": rules["fruit"]["inherits_cactus_random_tick_at_age"] + 1,
               "controlledInterval": CONTROL_INTERVAL, "naturalTicks": NATURAL_TICKS,
               "naturalSpeed": NATURAL_SPEED, "settleTicks": SETTLE_TICKS}
    analyses = {}
    for spec in variants:
        by_pos = {tuple(entry["pos"]): entry for entry in spec["blocks"]}
        air = tuple(spec["fruit"]) not in by_pos
        hits = fixture["growthHits"] * CYCLES
        analyses[spec["id"]] = {
            "geometry": {name: spec[name] for name in ("mother", "tip", "fruit", "cutter", "outlet", "hoppers")},
            "blocks": len(by_pos),
            "materials": dict(Counter(entry["block"] for entry in spec["blocks"])),
            "static_violations": [] if air else [{
                "id": "fruit_requires_air", "pos": spec["fruit"], "found": by_pos[tuple(spec["fruit"])]["block"]
            }],
            "predicted_controlled": {"growth_hits": hits, "third_segments": CYCLES, "fruit_plants": CYCLES if air else 0},
            "collection": "requires game measurement",
        }
    return fixture, {"status": "CANDIDATES", "rule_pack": rules["id"], "profile": profile["id"],
                     "method": "Compare two collector heights, replace the glass cutter with a collecting hopper, "
                               "then cover only the fruit cell as a negative control.",
                     "layouts": analyses}


def packaged_jars(name, content):
    yield name, content
    with ZipFile(io.BytesIO(content)) as archive:
        metadata = json.loads(archive.read("fabric.mod.json"))
        for entry in metadata.get("jars", ()):
            path = entry["file"]
            yield from packaged_jars(Path(path).name, archive.read(path))


def get_mods(profile, offline):
    MODS.mkdir(parents=True, exist_ok=True)
    runtime = MODS / "runtime"
    runtime.mkdir(exist_ok=True)
    files = {}
    for entry in profile["artifacts"]:
        path = MODS / entry["file"]
        if path.is_file():
            content = path.read_bytes()
        elif offline:
            raise FileNotFoundError(f"Missing {path}. Replay once without --offline to fetch the pinned profile.")
        else:
            request = urllib.request.Request(entry["download"], headers={"User-Agent": "Minecraft-Engineering/GameTest"})
            with urllib.request.urlopen(request, timeout=45) as response:
                content = response.read(entry["bytes"] + 1)
        if len(content) != entry["bytes"] or hashlib.sha512(content).hexdigest() != entry["sha512"]:
            raise ValueError(f"Official artifact hash mismatch: {path}")
        if not path.exists():
            path.write_bytes(content)
        for name, jar in packaged_jars(path.name, content):
            if name in files and files[name] != jar:
                raise ValueError(f"Conflicting packaged mod named {name}")
            files[name] = jar
    # Loom removes Jar-in-Jar entries from development dependencies. Give its remapper
    # the exact publisher-bundled jars as direct inputs.
    if {path.name for path in runtime.glob("*.jar")} - files.keys():
        raise ValueError(f"Unexpected jars in the Ecologics runtime: {runtime}")
    for name, content in files.items():
        path = runtime / name
        if not path.is_file() or path.read_bytes() != content:
            path.write_bytes(content)
    return runtime


def capture_game(directory, *, gradle, offline):
    profile = evidence.load_json(PACK / "profile.json")
    mods = get_mods(profile, offline)
    runtime = arbiter_case.run_game_test(directory, gradle=gradle, offline=offline, profile_mods=mods)
    shutil.copyfile(runtime / "config" / "ecologics.json", directory / "ecologics-config.json")


def validate(directory, *, gradle, offline):
    capture_game(directory, gradle=gradle, offline=offline)
    return assess(directory)


def summarize_trial(samples, trial, mature_age):
    transitions = list(zip(samples, samples[1:]))
    segments = sum(not previous["tip"] and current["tip"] for previous, current in transitions)
    cuts = sum(previous["tip"] and not current["tip"] for previous, current in transitions)
    plants = sum(previous["fruitAge"] < 0 <= current["fruitAge"] for previous, current in transitions)
    removals = sum(previous["fruitAge"] >= 0 > current["fruitAge"] for previous, current in transitions)
    first = next((sample["tick"] for sample in samples if sample["pearOut"] > 0), None)
    max_age = max(row["fruitAge"] for row in samples)
    last = samples[-1]
    return {
        "mode": trial["mode"], "layout": trial["layout"], "origin": trial["origin"],
        "ticks": last["tick"], "growth_hits": sum(sample["forcedHit"] for sample in samples),
        "third_segments": segments, "third_segments_cut": cuts, "fruit_plants": plants,
        "fruit_plants_cleared": removals, "highest_fruit_age": max_age,
        "pear_in_barrel": last["pearOut"], "cactus_in_barrel": last["cactusOut"],
        "pear_left_in_hoppers": last["pearInHoppers"], "pear_loose_at_end": last["pearFlying"],
        "cactus_drop_observed": any(row["cactusLoose"] > 0 or row["cactusOut"] > 0 for row in samples),
        "first_pear_gt": first, "min_mother_height": min(sample["mother"] for sample in samples),
        "pear_capture_fraction": round(last["pearOut"] / plants, 4) if plants and max_age < mature_age else None,
        "continuous": [sample["tick"] for sample in samples] == list(range(last["tick"] + 1))
                      and all(b["worldTick"] == a["worldTick"] + 1 for a, b in zip(samples, samples[1:])),
        "empty_start": all(samples[0][key] == 0 for key in ("pearOut", "cactusOut", "pearInHoppers", "pearFlying")),
        "outlet_valid": all(sample["pearOut"] >= 0 for sample in samples),
    }


def assess(directory):
    fixture_path = directory / "fixture.json"
    game_path = directory / "game.jsonl"
    fixture = evidence.load_json(fixture_path)
    layout = evidence.load_json(directory / "layout-result.json")
    profile = evidence.load_json(PACK / "profile.json")
    rules = evidence.load_json(PACK / "rules.json")
    settings_path = directory / "ecologics-config.json"
    settings = evidence.load_json(settings_path)
    with game_path.open(encoding="utf-8") as file:
        trace = [json.loads(line) for line in file]
    header = trace[0]
    trials = {row["trial"]: row for row in trace if row["type"] == "trial"}
    samples = defaultdict(list)
    for row in trace:
        if row["type"] == "sample":
            samples[row["trial"]].append(row)
    outcomes = {key: summarize_trial(samples[key], trial, rules["fruit"]["mature_drop_age"])
                for key, trial in trials.items()}
    tests = ET.parse(directory / "gametest.xml").findall(".//testcase")
    natural_driver = next(row for row in trace if row["type"] == "natural_driver")
    controlled_ticks = (fixture["controlledCycles"] * fixture["growthHits"] * fixture["controlledInterval"]
                        + fixture["settleTicks"])
    checks = {
        "fixture": header["fixtureSha256"] == evidence.sha256(fixture_path) and header["design"] == fixture["name"]
                   and fixture["profile"] == profile["id"]
                   and fixture["rulePackSha256"] == evidence.sha256(PACK / "rules.json"),
        "profile": header["game"] == profile["minecraft"] and header["mods"].get("fabricloader") == profile["loader"]
                   and all(header["mods"].get(mod) == version for mod, version in profile["mods"].items())
                   and settings["desert"]["pricklyPearGrowthChance"] == rules["fruit"]["default_growth_chance"],
        "native_gametest": len(tests) == 1 and not any(test.find(tag) is not None
                           for test in tests for tag in ("failure", "error", "skipped")),
        "sampling": set(trials) == set(samples) == {f"{mode}/{key}" for mode in ("controlled", "natural")
                                                  for key in VARIANTS}
                    and all(row["empty_start"] and row["outlet_valid"] and row["continuous"]
                        and row["ticks"] == (controlled_ticks if row["mode"] == "controlled" else
                                             fixture["naturalTicks"] + fixture["settleTicks"])
                        for row in outcomes.values()),
        "natural_phase": not natural_driver["spectator"] and header["world"]["controlledRandomTickSpeed"] == 0
                         and header["world"]["naturalRandomTickSpeed"] == fixture["naturalSpeed"],
        "mother_untouched": all(row["min_mother_height"] == 2 for row in outcomes.values()),
        "blocks_clear_for_next_cycle": all(row["third_segments"] == row["third_segments_cut"]
                                           and row["fruit_plants"] == row["fruit_plants_cleared"]
                                           for row in outcomes.values()),
    }
    controlled = {row["layout"]: row for row in outcomes.values() if row["mode"] == "controlled"}
    natural = {row["layout"]: row for row in outcomes.values() if row["mode"] == "natural"}
    differences = {key: {field: controlled[key][field] - value
                        for field, value in spec["predicted_controlled"].items()}
                   for key, spec in layout["layouts"].items()}
    checks["controlled_prediction"] = not any(value for diff in differences.values() for value in diff.values())
    checks["capped_comparison"] = all(row["fruit_plants"] == row["pear_in_barrel"] == 0
                                      and row["third_segments_cut"] > 0 and row["cactus_drop_observed"]
                                      for row in (controlled["roofed"], natural["roofed"]))
    scores = {}
    for key in VARIANTS:
        rows = (controlled[key], natural[key])
        if not all(row["pear_in_barrel"] >= 2 and row["pear_capture_fraction"] is not None for row in rows):
            continue
        recovered = sum(row["pear_in_barrel"] for row in rows)
        formed = sum(row["fruit_plants"] for row in rows)
        stranded = sum(row["pear_loose_at_end"] + row["pear_left_in_hoppers"] for row in rows)
        scores[key] = {"delivered": recovered, "formed": formed, "stranded_at_end": stranded,
                       "blocks": layout["layouts"][key]["blocks"]}
    winner = min(scores, key=lambda key: (-scores[key]["delivered"] / scores[key]["formed"],
                 scores[key]["stranded_at_end"], scores[key]["blocks"]), default=None)
    checks["repeatable_automatic_collection"] = winner is not None
    observation = {"minecraft": header["game"], "java": header["java"], "mods": header["mods"],
                   "mojang_server_sha1": evidence.SERVER_SHA1, "world": header["world"],
                   "id": profile["id"], "artifacts": profile["artifacts"],
                   "ecologics_config_sha256": evidence.sha256(settings_path)}
    report = {"status": "PASS" if all(checks.values()) else "FAIL", "case": fixture["name"],
              "profile": observation, "checks": checks, "trials": outcomes, "winner": winner,
              "controlled_model_differences": differences, "measured_candidate_scores": scores,
              "ranking": "Maximize delivered pears per formed young fruit across both windows, "
                         "then minimize loose or unforwarded fruit, then minimize blocks.",
              "fixture_sha256": evidence.sha256(fixture_path), "game_sha256": evidence.sha256(game_path),
              "profile_sha256": hashlib.sha256(json.dumps(observation, sort_keys=True).encode()).hexdigest(),
              "limits": ["Controlled hits exercise real block code with randomTickSpeed zero.",
                         "Natural trials use accelerated random ticks and a stationary test player.",
                         "Collection and item trajectories are GameTest measurements, not model predictions."]}
    evidence.write_json(directory / "report.json", report)
    with (directory / "trace.csv").open("w", newline="", encoding="utf-8") as file:
        fields = next(iter(samples.values()))[0].keys()
        output = csv.DictWriter(file, fieldnames=fields)
        output.writeheader()
        output.writerows(row for rows in samples.values() for row in rows)
    if winner is not None and report["status"] == "PASS":
        physical = next(spec for spec in fixture["specimens"] if spec["id"] == winner)
        litematic.export(directory / "winner.litematic", "MCE Ecologics Pear Farm", physical["blocks"],
                         description="Automatic prickly pear harvester for Ecologics 2.2.2")
        evidence.write_json(directory / "winner-mapping.json", {
            "id": winner, "profile": fixture["profile"], "fruit_item": fixture["fruitItem"],
            "tested_fixture_sha256": report["fixture_sha256"], **layout["layouts"][winner],
        })
    return report


def summarize(report):
    return {"status": report["status"], "winner": report["winner"], "profile_sha256": report["profile_sha256"],
            "trials": report["trials"]}


def describe(report, directory=None):
    winner = report["winner"] or "no validated layout"
    return f"{report['status']} {winner}, {len(report['trials'])} GameTest trials" + (
        f". {directory}" if directory is not None else "")
