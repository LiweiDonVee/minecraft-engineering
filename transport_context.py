"""Select and verify short transport mechanisms across vanilla 1.20.1 dimensions."""

import json
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

import arbiter_case
import evidence


CASES = ("transport-dimensions",)
RULES = Path(__file__).resolve().parent / "rule-packs" / "vanilla-transport-1.20.1" / "dimensions.json"
ITEMS = 16
DURATION = 220
PUSH_TICK = 16


def block(x, y, z, name, **states):
    return {"pos": [x, y, z], "block": f"minecraft:{name}", "states": states}


def water_lane():
    blocks = [block(7, -1, 0, "barrel"), block(7, 0, 0, "hopper", facing="down", enabled="true"),
              block(0, 1, 0, "dispenser", facing="east"), block(8, 1, 0, "glass")]
    blocks.extend(block(x, 0, 0, "obsidian") for x in range(1, 7))
    blocks.extend(block(x, 1, z, "glass") for x in range(1, 9) for z in (-1, 1))
    return {"id": "water", "blocks": blocks, "output": [7, -1, 0], "inventory": [7, 0, 0],
            "driver": [0, 1, 0], "power": [-1, 1, 0], "source": [1, 1, 0], "spawn": [2.5, 1.25, 0.5]}


def hopper_lane():
    blocks = [block(0, 1, 0, "barrel"), block(5, 0, 0, "barrel")]
    blocks.extend(block(x, 0, 0, "hopper", facing="east", enabled="true") for x in range(5))
    return {"id": "hopper", "blocks": blocks, "output": [5, 0, 0], "inventory": [0, 0, 0], "input": [0, 1, 0]}


def ice_lane():
    blocks = [block(8, -1, 0, "barrel"), block(8, 0, 0, "hopper", facing="down", enabled="true"),
              block(1, 0, 0, "white_glazed_terracotta"), block(0, 1, 0, "piston", facing="east"),
              block(1, 1, 0, "slime_block"), block(9, 1, 0, "glass")]
    blocks.extend(block(x, 0, 0, "packed_ice") for x in range(2, 8))
    return {"id": "ice_push", "blocks": blocks, "output": [8, -1, 0], "inventory": [8, 0, 0],
            "driver": [0, 1, 0], "power": [-1, 1, 0], "spawn": [2.5, 1.25, 0.5]}


def prepare(case):
    if case not in CASES:
        raise ValueError(f"Unknown transport context {case}")
    rules = evidence.load_json(RULES)
    fixtures = [water_lane(), hopper_lane(), ice_lane()]
    filters = [{"item": "minecraft:cobblestone", "counts": [41, 42]},
               {"item": "minecraft:ender_pearl", "counts": [10, 11]}]
    fixture = {"name": case, "kind": "transport_dimensions", "rulesSha256": evidence.sha256(RULES),
               "dimensions": list(rules["dimensions"]), "items": ITEMS, "ticks": DURATION,
               "pushTick": PUSH_TICK, "lanes": fixtures, "filterThresholds": filters}
    predictions = {}
    for dimension, environment in rules["dimensions"].items():
        required = rules["water_source"]["requires"]["ultraWarm"]
        water_possible = environment["ultraWarm"] == required
        predictions[dimension] = {
            "ultraWarm": environment["ultraWarm"],
            "water": {"source_expected": water_possible,
                      "reason": "valid water bucket source" if water_possible else "ultraWarm bucket placement evaporates"},
            "candidates": ["water", "hopper", "ice_push"] if water_possible else ["hopper", "ice_push"],
        }
    return fixture, {"status": "CANDIDATES", "rule_pack": rules["id"], "profiles": predictions,
                     "filter_signal_predictions": {probe["item"]: [2, 3] for probe in filters}}


def validate(directory, *, gradle, offline):
    arbiter_case.run_game_test(directory, gradle=gradle, offline=offline)
    return assess(directory)


def assess(directory):
    fixture_path = directory / "fixture.json"
    trace_path = directory / "game.jsonl"
    fixture = evidence.load_json(fixture_path)
    solved = evidence.load_json(directory / "layout-result.json")
    rows = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
    header = rows[0]
    warmup = next((row for row in rows if row["type"] == "warmup"), {})
    native = ET.parse(directory / "gametest.xml").findall(".//testcase")
    trials = {row["id"]: row for row in rows if row["type"] == "lane"}
    samples = defaultdict(list)
    for row in rows:
        if row["type"] == "sample":
            samples[row["id"]].append(row)
    checks = {
        "fixture": header["fixtureSha256"] == evidence.sha256(fixture_path)
                   and (fixture, solved) == prepare(fixture["name"]),
        "vanilla_profile": header["game"] == "1.20.1" and header["mods"] == evidence.EXPECTED_MODS,
        "dimensions_ready_before_measurement": warmup.get("allLanesEntityTicking") is True,
        "native_gametest": len(native) == 1 and not any(native[0].find(flag) is not None
                           for flag in ("failure", "error", "skipped")),
        "coverage": set(trials) == set(samples) == {
            f"{dimension}/{lane['id']}" for dimension in fixture["dimensions"] for lane in fixture["lanes"]},
    }
    reports = {}
    differences = {}
    for key, trial in trials.items():
        trace = samples[key]
        lane = trial["lane"]
        dimension = trial["dimension"]
        prediction = solved["profiles"][dimension]
        water_possible = prediction["water"]["source_expected"]
        expected_out = 0 if lane == "water" and not water_possible else fixture["items"]
        last = trace[-1]
        first = next((sample["tick"] for sample in trace if sample["delivered"] > 0), None)
        result = {
            "dimension": dimension, "lane": lane, "origin": trial["origin"], "ultraWarm": trial["ultraWarm"],
            "delivered": last["delivered"], "at_outlet_hopper": last["stock"], "ground_items": last["ground"],
            "first_delivery_gt": first, "water_at_source": last["water"], "bucket_returned": last["emptyBucket"],
        }
        if lane == "ice_push":
            before = trace[:fixture["pushTick"] + 1]
            start_x = before[0].get("itemX")
            stable = start_x is not None and all(
                row.get("itemX") is not None and abs(row["itemX"] - start_x) < 0.001 for row in before)
            result.update(ice_is_stationary_without_impulse=stable,
                          piston_extended=any(row["extended"] for row in trace))
        reports[key] = result
        differences[key] = {"delivered": last["delivered"] - expected_out}
        checks[key] = (
            trial["ultraWarm"] == prediction["ultraWarm"]
            and [row["tick"] for row in trace] == list(range(fixture["ticks"] + 1))
            and all(row["worldTick"] == trace[0]["worldTick"] + row["tick"] for row in trace)
            and trace[0]["delivered"] == 0 and last["delivered"] == expected_out and last["stock"] == 0
            and last["ground"] == fixture["items"] - expected_out
            and (lane != "water" or (last["water"] == water_possible and last["emptyBucket"]))
            and (lane != "ice_push" or (result["ice_is_stationary_without_impulse"] and result["piston_extended"])))
    filters = {row["item"]: row["signal"] for row in rows if row["type"] == "filter"}
    checks["comparator_thresholds"] = filters == solved["filter_signal_predictions"]
    report = {"status": "PASS" if all(checks.values()) else "FAIL", "checks": checks, "trials": reports,
              "comparator_signals": filters, "model_differences": differences, "profile": header,
              "readiness": warmup,
              "raw_trace_sha256": evidence.sha256(trace_path), "exposure_gt": fixture["ticks"],
              "scope": "Single short line, forced ticking in isolated vanilla dimensions. "
                       "Comparator inventory thresholds only, no full sorter or chunk-loader topology."}
    evidence.write_json(directory / "report.json", report)
    return report


def summarize(report):
    return {key: report[key] for key in ("status", "trials", "comparator_signals", "model_differences")}


def describe(report, directory=None):
    suffix = f". {directory}" if directory else ""
    counts = {key.split(":")[-1]: row["delivered"] for key, row in report["trials"].items()}
    return f"{report['status']} vanilla dimension transport {counts}{suffix}"
