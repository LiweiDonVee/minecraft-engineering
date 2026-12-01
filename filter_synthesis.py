"""Find a target reserve, filler allocation and wire length for a paired sorter cell."""

import json
import xml.etree.ElementTree as ET
from collections import Counter
from itertools import combinations_with_replacement
from pathlib import Path

import arbiter_case
import evidence
from transport_context import block


CASE = "sorter-overflow"
CASES = (CASE,)
ROOT = Path(__file__).resolve().parent
RULES = ROOT / "rule-packs" / "vanilla-java-1.20.1" / "sorter.json"
DEFAULT_ORDER = ROOT / "examples" / CASE / "mixed-stock.json"
REFERENCE = {"target": "minecraft:cobblestone", "filler_stock": {"minecraft:paper": 4}, "max_wire": 4}
FOREIGN = "minecraft:apple"
MARKER = "minecraft:diamond"
EVENTS = {"foreign": 20, "one": 65, "fill": 120}
READS = {"rest": 12, "foreign": 55, "one": 105, "full": 740}
TICKS = 745


def order_input(value):
    request = evidence.load_json(DEFAULT_ORDER) if value is None else value
    valid_items = evidence.load_json(RULES)["max_stack"]
    if not isinstance(request, dict) or set(request) != {"target", "filler_stock", "max_wire"}:
        raise ValueError("Expected target, filler_stock and max_wire")
    target, stock, wire = (request[key] for key in ("target", "filler_stock", "max_wire"))
    if not isinstance(target, str) or target not in valid_items:
        raise ValueError("Target must be an item with a stack limit in the sorter rule pack")
    if type(wire) is not int or not 1 <= wire <= 5:
        raise ValueError("max_wire must be an integer from 1 to 5")
    if (not isinstance(stock, dict) or any(item not in valid_items or item == target
                                          or type(count) is not int or not 0 <= count <= 64
                                          for item, count in stock.items())):
        raise ValueError("Filler stock must use non-target items in the rule pack with quantities from 0 to 64")
    return {"target": target, "filler_stock": dict(sorted(stock.items())), "max_wire": wire}


def comparator_signal(count, target, fillers, rules):
    units, caps = rules["fullness_units"], rules["max_stack"]
    occupied = count * (units // caps[target]) + sum(units // caps[item] for item in fillers)
    return int(occupied > 0) * rules["comparator_nonempty_bonus"] + (
        rules["comparator_fullness_scale"] * occupied // (rules["hopper_slots"] * units))


def endpoints(local, neighbor, length, loss):
    return [max(0, own - (length - 1) * loss, other - length * loss)
            for own, other in ((local, neighbor), (neighbor, local))]


def solve_order(order, rules):
    target = order["target"]
    cap = rules["max_stack"][target]
    stock = order["filler_stock"]
    loss = rules["wire_edge_loss"]
    limits = {length: {"examined": 0, "nominal": 0, "isolated": 0}
              for length in range(1, order["max_wire"] + 1)}
    winner = counterexample = None
    for fillers in combinations_with_replacement(stock, rules["hopper_slots"] - 1):
        if any(count > stock[item] for item, count in Counter(fillers).items()):
            continue
        full = comparator_signal(cap, target, fillers, rules)
        for preload in range(1, cap):
            rest, one = (comparator_signal(count, target, fillers, rules) for count in (preload, preload + 1))
            for length, counts in limits.items():
                counts["examined"] += 1
                quiet = endpoints(rest, rest, length, loss)
                active = endpoints(one, rest, length, loss)
                if any(quiet) or active[0] == 0 or active[1] != 0:
                    continue
                counts["nominal"] += 1
                saturated = endpoints(full, rest, length, loss)
                candidate = {"wire": length, "target_preload": preload, "target_capacity": cap, "fillers": list(fillers),
                             "signal": {"rest": rest, "one": one, "full": full},
                             "endpoints": {"rest": quiet, "one": active, "full": saturated}}
                if saturated[1] == 0:
                    counts["isolated"] += 1
                    score = (length, preload, fillers)
                    if winner is None or score < winner[0]:
                        winner = (score, candidate)
                else:
                    score = (saturated[1], length, preload, fillers)
                    if counterexample is None or score < counterexample[0]:
                        counterexample = (score, candidate)
    return {"order": order, "status": "FEASIBLE_MODEL" if winner else "UNSAT", "by_wire_length": {str(k): v for k, v in limits.items()},
            "selected": winner[1] if winner else None, "nominal_only": counterexample[1] if counterexample else None}


def rig(name, order, candidate):
    wire = candidate["wire"]
    last = wire + 1
    blocks = [block(0, 3, 0, "hopper", facing="down", enabled="true")]
    for z in (0, 1):
        blocks.extend(block(x, 1, z, "stone") for x in range(1, last + 1))
        blocks.extend([block(0, 2, z, "hopper", facing="west", enabled="true"),
                       block(1, 2, z, "comparator", facing="west", mode="compare", powered="false"),
                       block(last + 1, 1, z, "redstone_wall_torch", facing="east", lit="true"),
                       block(last + 1, 0, z, "hopper", facing="down", enabled="false"),
                       block(last + 1, -1, z, "barrel")])
        blocks.extend(block(x, 2, z, "redstone_wire") for x in range(2, last + 1))
    return {"id": name, "target": order["target"], "wire": wire, "preload": candidate["target_preload"],
            "targetCapacity": candidate["target_capacity"], "fillers": candidate["fillers"], "blocks": blocks}


def prepare(case, order=None):
    if case != CASE:
        raise ValueError(f"Unknown filter case: {case}")
    order = order_input(order)
    rules = evidence.load_json(RULES)
    result = solve_order(order, rules)
    reference = solve_order(REFERENCE, rules)
    plans = {"reference": reference, "requested": result}
    if result["selected"] and result["selected"]["wire"] > 1 and order != REFERENCE:
        shorter = {**order, "max_wire": result["selected"]["wire"] - 1}
        plans["shorter"] = solve_order(shorter, rules)
        if order["target"] not in REFERENCE["filler_stock"] and order["filler_stock"] != REFERENCE["filler_stock"]:
            # This control deliberately provides different stock; it cannot satisfy the original inventory budget.
            replacement = {**shorter, "filler_stock": REFERENCE["filler_stock"]}
            plans["replacement_stock"] = solve_order(replacement, rules)
    rigs = []
    for name, plan in plans.items():
        candidate = plan["selected"] or plan["nominal_only"]
        if candidate is not None:
            rigs.append(rig(name, plan["order"], candidate))
    fixture = {"name": case, "kind": "sorter_overflow", "order": order, "rulesSha256": evidence.sha256(RULES),
               "rigs": rigs, "events": EVENTS, "reads": READS, "ticks": TICKS, "foreign": FOREIGN, "marker": MARKER}
    return fixture, {**result, "profile": rules["profile"], "controls": plans,
                     "scope": "Two parallel dust strips, one target stack, and four occupied single-item filler slots absent from inflow."}


def validate(directory, *, gradle, offline):
    arbiter_case.run_game_test(directory, gradle=gradle, offline=offline)
    return assess(directory)


def assess(directory):
    fixture_path = directory / "fixture.json"
    trace_path = directory / "game.jsonl"
    fixture = evidence.load_json(fixture_path)
    solved = evidence.load_json(directory / "layout-result.json")
    rows = [json.loads(line) for line in trace_path.read_bytes().splitlines()]
    header, = [row for row in rows if row["type"] == "header"]
    tests = ET.parse(directory / "gametest.xml").findall(".//testcase")
    checks = {
        "profile": header["game"] == "1.20.1" and header["mods"] == evidence.EXPECTED_MODS,
        "fixture": header["design"] == CASE and header["fixtureSha256"] == evidence.sha256(fixture_path)
                   and (fixture, solved) == prepare(CASE, fixture["order"]),
        "native_test": len(tests) == 1 and not any(tests[0].find(tag) is not None for tag in ("failure", "error", "skipped")),
    }
    rules = evidence.load_json(RULES)
    trials = {}
    for rig_spec in fixture["rigs"]:
        name = rig_spec["id"]
        plan = solved["controls"][name]
        candidate = plan["selected"] or plan["nominal_only"]
        sample = [row for row in rows if row.get("id") == name and row["type"] == "sample"]
        setup, = [row for row in rows if row.get("id") == name and row["type"] == "setup"]
        expected_items = {rig_spec["target"], *rig_spec["fillers"]}
        checks[f"cap:{name}"] = setup["stackCaps"] == {item: rules["max_stack"][item] for item in expected_items}
        checks[f"clock:{name}"] = ([row["tick"] for row in sample] == list(range(TICKS + 1))
                                   and all(row["worldTick"] == sample[0]["worldTick"] + row["tick"] for row in sample))
        phases = {phase: sample[tick] for phase, tick in READS.items()}
        stop = phases["full"]
        preload, cap = candidate["target_preload"], candidate["target_capacity"]
        reserved = [[item, 1] for item in candidate["fillers"]]
        checks[f"inventory:{name}"] = all(
            row["target"][0] + row["inletTarget"] == preload + int(row["tick"] >= EVENTS["one"])
            + (cap - preload) * int(row["tick"] >= EVENTS["fill"])
            and row["target"][1] == preload and row["fills"] == [reserved, reserved]
            and row["inletForeign"] == int(row["tick"] >= EVENTS["foreign"])
            and [a + b for a, b in zip(row["witnessOut"], row["witnessHeld"])] == [1, 1]
            for row in sample)
        checks[f"feed:{name}"] = ([phases[phase]["target"][0] for phase in READS] == [preload, preload, preload + 1, cap]
                                  and stop["inletTarget"] == 1)
        for phase, observed in phases.items():
            model_phase = "rest" if phase == "foreign" else phase
            power = candidate["endpoints"][model_phase]
            checks[f"{name}:{phase}"] = (observed["comparator"] == [candidate["signal"][model_phase], candidate["signal"]["rest"]]
                                         and observed["endpoint"] == power and observed["witnessOut"] == [int(p > 0) for p in power])
        first_neighbor = next((row["tick"] for row in sample if row["witnessOut"][1]), None)
        checks[f"neighbor_event:{name}"] = ((first_neighbor is not None) == (candidate["endpoints"]["full"][1] > 0)
                                            and (first_neighbor is None or first_neighbor >= EVENTS["fill"]))
        trials[name] = {"modeled_status": plan["status"], "wire": candidate["wire"], "preload": preload,
                        "filters": {phase: {key: row[key] for key in ("target", "comparator", "endpoint", "witnessOut")}
                                    for phase, row in phases.items()}, "first_neighbor_receipt_gt": first_neighbor}
    requested_probe = ("selected" if solved["selected"] else "nominal_counterexample") if "requested" in trials else "NOT_RUN"
    report = {"status": "PASS" if all(checks.values()) else "FAIL", "requested_status": solved["status"],
              "requested_probe": requested_probe, "checks": checks, "trials": trials,
              "header": header, "trace_sha256": evidence.sha256(trace_path)}
    evidence.write_json(directory / "report.json", report)
    return report


def summarize(report):
    return {key: report[key] for key in ("status", "requested_status", "requested_probe", "trials")}


def describe(report, directory=None):
    receipts = {name: row["filters"]["full"]["witnessOut"][1] for name, row in report["trials"].items()}
    suffix = f". {directory}" if directory else ""
    return f"{report['status']} sorter observations, requested={report['requested_status']}, adjacent transfers={receipts}{suffix}"
