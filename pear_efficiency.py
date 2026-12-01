"""Compare pear farm layouts at equal plant counts and two separate clocks."""

import hashlib
import json
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict

import evidence
import litematic
import pear_farm


CASES = ("ecologics-pear-screen", "ecologics-pear-hour")
KINDS = ("baseline", "upper", "shared")
GAME_HOUR = 72_000
DEFAULT_RANDOM_SPEED = 3
CONTROL_CYCLES = 16
HIT_EVERY = 4
DRAIN = 120


def top_row(count):
    """One continuous upper collector around a line of cactus crowns."""
    blocks = []
    plants = []
    last_x = 2 * count + 1
    block = pear_farm.block
    for x in range(1, last_x + 1):
        blocks.append(block(x, 4, 1, "hopper", facing="down" if x == last_x else "east", enabled="true"))
        blocks.append(block(x, 4, 3, "hopper", facing="north" if x == last_x else "east", enabled="true"))
        if x % 2:
            blocks.append(block(x, 4, 2, "hopper", facing="north", enabled="true"))
        else:
            blocks.extend((block(x, 0, 2, "glass"), block(x, 1, 2, "sand"),
                           block(x, 2, 2, "cactus", age="0"), block(x, 3, 2, "cactus", age="0")))
            plants.append({"base": [x, 2, 2], "crown": [x, 3, 2]})
    outlet = [last_x, 3, 1]
    blocks.append(block(*outlet, "barrel"))
    return blocks, plants, outlet


def prepare(case):
    if case not in CASES:
        raise ValueError(f"Unknown pear efficiency case {case}")
    rules_path = pear_farm.PACK / "rules.json"
    rules = evidence.load_json(rules_path)
    profile = evidence.load_json(pear_farm.PACK / "profile.json")
    fruit_rule = rules["fruit"]
    fruit_offset = fruit_rule["planting_cell_above_second_cactus"]
    growth_hits = fruit_rule["inherits_cactus_random_tick_at_age"] + 1
    baseline = pear_farm.specimen("ring", fruit_offset)
    specimens = {}
    analyses = {}
    for kind in KINDS:
        if kind == "baseline":
            blocks, outlet = baseline["blocks"], baseline["outlet"]
            plants = [dict(zip(("base", "crown"), baseline["mother"]))]
        else:
            blocks, plants, outlet = top_row(3 if kind == "shared" else 1)
        by_pos = {tuple(entry["pos"]): entry["block"] for entry in blocks}
        hoppers = [list(pos) for pos, block in by_pos.items() if block == "minecraft:hopper"]
        for plant in plants:
            x, y, z = plant["crown"]
            plant.update(tip=[x, y + 1, z], fruit=[x, y + fruit_offset, z])
            if tuple(plant["tip"]) in by_pos or tuple(plant["fruit"]) in by_pos:
                raise ValueError(f"Layout {kind} occupies a growth cell")
        specimens[kind] = {"blocks": blocks, "plants": plants, "outlet": outlet, "hoppers": hoppers}
        analyses[kind] = {
            "plants_per_module": len(plants), "blocks_per_module": len(blocks),
            "hoppers_per_module": len(hoppers), "materials": dict(Counter(by_pos.values())),
            "controlled_young_fruit_per_module": CONTROL_CYCLES * len(plants),
        }
    trials = []
    for row in range(2):
        for column, kind in enumerate(KINDS if row == 0 else reversed(KINDS)):
            positions = (1,) if kind == "shared" else (0, 1, 2)
            for slot in positions:
                trials.append({"id": f"{kind}-{row}-{slot}", "layout": kind,
                               "origin": [2 + column * 48 + slot * 14, 10, 2 + row * 24]})
    controlled = case == CASES[0]
    input_ticks = CONTROL_CYCLES * growth_hits * HIT_EVERY if controlled else GAME_HOUR
    fixture = {
        "name": case, "kind": "ecologics_pear_efficiency", "mode": "controlled" if controlled else "default",
        "specimens": specimens, "trials": trials, "profile": profile["id"],
        "rulePackSha256": evidence.sha256(rules_path), "fruitBlock": fruit_rule["block"], "fruitItem": fruit_rule["item"],
        "randomTickSpeed": 0 if controlled else DEFAULT_RANDOM_SPEED,
        "inputTicks": input_ticks, "drainTicks": DRAIN, "hitEvery": HIT_EVERY if controlled else 0,
        "stockEvery": 256 if controlled else 7200, "player": [64, 10, 46],
    }
    return fixture, {
        "status": "CANDIDATES", "mode": fixture["mode"], "profile": profile["id"],
        "plants_per_layout": 6, "layouts": analyses,
        "expected_long_run_growths_per_plant_hour_at_speed_3": 3 * GAME_HOUR / (4096 * growth_hits),
    }


def validate(directory, *, gradle, offline):
    pear_farm.capture_game(directory, gradle=gradle, offline=offline)
    return assess(directory)


def trial_result(trial, snapshots, fixture, mature_age):
    spec = fixture["specimens"][trial["layout"]]
    start, end, drained = snapshots[0], snapshots[-2], snapshots[-1]
    keys = ("pearOut", "inHoppers", "loose")
    formed = drained["formed"]
    unknown = formed - sum(drained[key] for key in keys)
    stock_ticks = list(range(0, fixture["inputTicks"], fixture["stockEvery"]))
    stock_ticks.extend((fixture["inputTicks"], fixture["inputTicks"] + fixture["drainTicks"]))
    return {
        "layout": trial["layout"], "origin": trial["origin"], "plants": len(spec["plants"]),
        "third_segments": drained["grown"], "fruit_formed": formed, "fruit_cleared": drained["fruitCleared"],
        "cut": drained["cut"], "cactus_delivered": drained["cactusOut"],
        "delivered_in_window": end["pearOut"], "delivered_after_drain": drained["pearOut"],
        "in_hoppers_at_end": drained["inHoppers"], "loose_at_end": drained["loose"],
        "unaccounted_at_end": unknown, "highest_fruit_age": drained["highestAge"],
        "valid": [row["tick"] for row in snapshots] == stock_ticks
                 and all(row["worldTick"] == start["worldTick"] + row["tick"] for row in snapshots)
                 and drained["sampledTicks"] == stock_ticks[-1] + 1
                 and all(start[key] == 0 for key in (*keys, "grown", "formed", "cactusOut"))
                 and all(age == 0 for age in start["crownAges"])
                 and drained["minMotherBlocks"] == 2 * len(spec["plants"])
                 and drained["highestAge"] < mature_age and unknown >= 0
                 and drained["grown"] == drained["cut"] == drained["formed"] == drained["fruitCleared"]
                 and all(row["pearOut"] >= 0 and row["inHoppers"] >= 0 for row in snapshots),
    }


def assess(directory):
    fixture_path = directory / "fixture.json"
    game_path = directory / "game.jsonl"
    fixture = evidence.load_json(fixture_path)
    proposal = evidence.load_json(directory / "layout-result.json")
    profile = evidence.load_json(pear_farm.PACK / "profile.json")
    rules_path = pear_farm.PACK / "rules.json"
    rules = evidence.load_json(rules_path)["fruit"]
    config_path = directory / "ecologics-config.json"
    settings = evidence.load_json(config_path)
    with game_path.open(encoding="utf-8") as entries:
        header = json.loads(next(entries))
        snapshots = defaultdict(list)
        for entry in map(json.loads, entries):
            snapshots[entry["trial"]].append(entry)
    trials = {trial["id"]: trial_result(trial, snapshots[trial["id"]], fixture, rules["mature_drop_age"])
              for trial in fixture["trials"]}
    xml = ET.parse(directory / "gametest.xml").findall(".//testcase")
    checks = {
        "model_recomputed": (fixture, proposal) == prepare(fixture["name"]),
        "fixture_and_rules": header["fixtureSha256"] == evidence.sha256(fixture_path)
                             and fixture["rulePackSha256"] == evidence.sha256(rules_path)
                             and fixture["profile"] == profile["id"] and header["design"] == fixture["name"],
        "profile": header["game"] == profile["minecraft"] and header["mods"].get("fabricloader") == profile["loader"]
                   and all(header["mods"].get(key) == version for key, version in profile["mods"].items())
                   and settings["desert"]["pricklyPearGrowthChance"] == rules["default_growth_chance"],
        "native_gametest": len(xml) == 1 and not any(node.find(tag) is not None
                           for node in xml for tag in ("failure", "error", "skipped")),
        "clock": header["mode"] == fixture["mode"] and header["randomTickSpeed"] == fixture["randomTickSpeed"]
                 and header["worldDefaultRandomTickSpeed"] == DEFAULT_RANDOM_SPEED
                 and (fixture["mode"] == "controlled" or header["stationaryMockPlayer"]),
        "continuous_observation_and_balance": snapshots.keys() == trials.keys() and all(t["valid"] for t in trials.values()),
    }
    totals = {}
    for key, layout in proposal["layouts"].items():
        rows = [t for t in trials.values() if t["layout"] == key]
        plants = sum(row["plants"] for row in rows)
        formed = sum(row["fruit_formed"] for row in rows)
        out_in_window = sum(row["delivered_in_window"] for row in rows)
        out_after_drain = sum(row["delivered_after_drain"] for row in rows)
        hoppers = len(rows) * layout["hoppers_per_module"]
        totals[key] = {
            "modules": len(rows), "plants": plants, "hoppers": hoppers, "hoppers_per_plant": hoppers / plants,
            "blocks": len(rows) * layout["blocks_per_module"], "fruit_formed": formed,
            "delivered_in_window": out_in_window, "delivered_after_drain": out_after_drain,
            "in_hoppers_at_end": sum(row["in_hoppers_at_end"] for row in rows),
            "loose_at_end": sum(row["loose_at_end"] for row in rows),
            "unaccounted_at_end": sum(row["unaccounted_at_end"] for row in rows),
            "capture_after_drain": out_after_drain / formed if formed else None,
            "delivered_per_plant_hour": out_in_window / plants if fixture["mode"] == "default" else None,
            "delivered_per_hopper_hour": out_in_window / hoppers if fixture["mode"] == "default" else None,
        }
    checks["equal_plant_count"] = all(row["plants"] == proposal["plants_per_layout"] for row in totals.values())
    if fixture["mode"] == "controlled":
        checks["same_growing_opportunities"] = all(
            row["fruit_formed"] == row["plants"] * CONTROL_CYCLES for row in totals.values())
    else:
        checks["one_hour_and_live_output"] = (fixture["inputTicks"] == GAME_HOUR
                                              and all(row["delivered_in_window"] > 0 for row in totals.values()))
    pareto = [key for key, row in totals.items() if not any(
        other["hoppers"] <= row["hoppers"] and other["delivered_in_window"] >= row["delivered_in_window"]
        and (other["hoppers"] < row["hoppers"] or other["delivered_in_window"] > row["delivered_in_window"])
        for other in totals.values())]
    preferred = max(pareto, key=lambda key: totals[key]["delivered_in_window"] / totals[key]["hoppers"])
    report = {
        "status": "PASS" if all(checks.values()) else "FAIL", "mode": fixture["mode"], "checks": checks,
        "profile": {**header, "mojang_server_sha1": evidence.SERVER_SHA1,
                    "configuration_sha256": evidence.sha256(config_path), "artifacts": profile["artifacts"]},
        "input_ticks": fixture["inputTicks"], "drain_ticks": fixture["drainTicks"], "trials": trials,
        "layouts": totals, "pareto_output_and_hopper_count": pareto, "preferred_per_hopper": preferred,
        "fixture_sha256": evidence.sha256(fixture_path), "raw_trace_sha256": evidence.sha256(game_path),
        "long_run_growth_estimate_per_plant_hour": proposal["expected_long_run_growths_per_plant_hour_at_speed_3"],
    }
    evidence.write_json(directory / "report.json", report)
    if report["status"] == "PASS" and fixture["mode"] == "default":
        for key in pareto:
            spec = fixture["specimens"][key]
            litematic.export(directory / f"{key}.litematic", f"MCE pear {key}", spec["blocks"],
                             description="Ecologics 2.2.2 pear farm module from the default-tick benchmark")
            lower = [min(entry["pos"][axis] for entry in spec["blocks"]) for axis in range(3)]
            evidence.write_json(directory / f"{key}-mapping.json", {
                "profile": fixture["profile"], "world_relative_projection_origin": lower,
                "fruit_cells": [[value - offset for value, offset in zip(p["fruit"], lower)] for p in spec["plants"]],
                "outlet": [value - offset for value, offset in zip(spec["outlet"], lower)],
            })
    return report


def summarize(report):
    return {name: report[name] for name in ("status", "mode", "input_ticks", "layouts", "preferred_per_hopper")}


def describe(report, directory=None):
    counts = {key: row["delivered_in_window"] for key, row in report["layouts"].items()}
    suffix = f". {directory}" if directory else ""
    return f"{report['status']} {report['mode']} {report['input_ticks']} gt; pears in window {counts}{suffix}"
