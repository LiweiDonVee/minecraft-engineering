"""Plan and replay a bounded Java 1.20.1 two-stage smelting line."""

import json
import math
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import arbiter_case
import evidence
import litematic


CASE = "smooth-stone-line"
CASES = (CASE,)
RULES = Path(__file__).resolve().parent / "rule-packs" / "vanilla-java-1.20.1" / "smooth-stone.json"
DEFAULT_ORDER = {"quantity": 12, "deadline_gt": 1700, "max_furnaces": 4}
LIMITS = {"quantity": (1, 64), "deadline_gt": (1, 26_000), "max_furnaces": (0, 4)}
BLUEPRINT = "smooth-stone.litematic"
SIDECAR = "build.json"
ITEMS = ["minecraft:cobblestone", "minecraft:stone", "minecraft:smooth_stone", "minecraft:coal"]


def order_input(value):
    if value is None:
        return DEFAULT_ORDER.copy()
    if not isinstance(value, dict) or value.keys() != LIMITS.keys():
        raise ValueError("An order requires quantity, deadline_gt and max_furnaces")
    for key, (minimum, maximum) in LIMITS.items():
        number = value[key]
        if type(number) is not int or not minimum <= number <= maximum:
            raise ValueError(f"{key} must be an integer in [{minimum}, {maximum}]")
    return {key: value[key] for key in LIMITS}


def transfer_fault(quantity, lanes):
    start = 450 if quantity >= 3 * lanes else 60
    return {"lane": quantity % lanes, "start_gt": start, "end_gt": start + 720}


def estimate(quantity, lanes, rules, fault=None):
    """Schedule ideal round-robin feed with explicit, approximate hopper handoff times."""
    cook_a, cook_b = [recipe["cook_gt"] for recipe in rules["recipes"]]
    transfer = rules["hopper_cooldown_gt"]
    delivered = []
    for lane in range(lanes):
        a = b = moved = 0
        for slot, _ in enumerate(range(lane, quantity, lanes), start=1):
            a = max(a, (slot + 1) * transfer) + cook_a
            moved = max(a + 2 * transfer, moved + transfer)
            if fault and fault["lane"] == lane and fault["start_gt"] <= moved < fault["end_gt"]:
                moved = fault["end_gt"] + 2 * transfer
            b = max(b, moved) + cook_b
            delivered.append(b + 2 * transfer)
    return {"first_gt": min(delivered), "last_gt": max(delivered)}


def structure(lanes):
    blocks = []
    containers = {}
    channels = []
    links = []

    def put(identifier, position, kind, **states):
        blocks.append({"id": identifier, "pos": list(position), "block": f"minecraft:{kind}", "states": states})
        if kind in {"chest", "furnace", "hopper"}:
            containers[identifier] = list(position)
        return identifier

    for x in range(lanes):
        chest = {"facing": "north", "type": ("left" if x == 0 else "right") if lanes == 2 else "single", "waterlogged": "false"}
        output = put(f"output{x}", (x, 0, 0), "chest", **chest)
        out_hopper = put(f"out-hopper{x}", (x, 1, 0), "hopper", facing="down", enabled="true")
        furnace_b = put(f"furnace-b{x}", (x, 2, 0), "furnace", facing="north", lit="false")
        middle = put(f"middle{x}", (x, 3, 0), "hopper", facing="down", enabled="true")
        furnace_a = put(f"furnace-a{x}", (x, 4, 0), "furnace", facing="north", lit="false")
        inlet = put(f"in-hopper{x}", (x, 5, 0), "hopper", facing="down", enabled="true")
        source = put(f"source{x}", (x, 6, 0), "chest", **chest)
        fan_b = put(f"fuel-hopper-b{x}", (x, 2, 1), "hopper", facing="north", enabled="true")
        fuel_b = put(f"fuel-b{x}", (x, 3, 1), "chest", **chest)
        fan_a = put(f"fuel-hopper-a{x}", (x, 4, 1), "hopper", facing="north", enabled="true")
        fuel_a = put(f"fuel-a{x}", (x, 5, 1), "chest", **chest)
        put(f"lever-support{x}", (x, 3, -1), "stone")
        lever = put(f"service-lever{x}", (x, 3, -2), "lever", face="wall", facing="north", powered="false")
        channels.append({"lane": x, "furnaceA": furnace_a, "furnaceB": furnace_b,
                         "middle": middle, "outletHopper": out_hopper, "lever": lever, "leverPos": [x, 3, -2]})
        routes = ((source, inlet, furnace_a), (furnace_a, middle, furnace_b), (furnace_b, out_hopper, output),
                  (fuel_a, fan_a, furnace_a), (fuel_b, fan_b, furnace_b))
        for route in routes:
            links.extend({"type": "item.flow", "from": a, "to": b} for a, b in zip(route, route[1:]))
        links.append({"type": "redstone.signal", "from": lever, "to": middle, "via": f"lever-support{x}"})
    ports = {"source": [f"source{x}" for x in range(lanes)], "fuelA": [f"fuel-a{x}" for x in range(lanes)],
             "fuelB": [f"fuel-b{x}" for x in range(lanes)], "output": [f"output{x}" for x in range(lanes)]}
    if lanes == 2:
        links.extend({"type": "inventory.shared", "members": members} for members in ports.values())
    return {"blocks": blocks, "containers": containers, "channels": channels, "links": links, "ports": ports}


def prepare(case, order=None):
    rules = evidence.load_json(RULES)
    order = order_input(order)
    candidates = []
    cook_a, cook_b = [recipe["cook_gt"] for recipe in rules["recipes"]]
    for lanes in (1, 2):
        per_lane = math.ceil(order["quantity"] / lanes)
        # Allow two same-tick handoffs in the lower bound: at the second furnace and at delivery.
        optimistic = cook_a + cook_b + (per_lane - 1) * max(cook_a, cook_b) - 2
        forecast = estimate(order["quantity"], lanes, rules)
        budget_ok = 2 * lanes <= order["max_furnaces"]
        candidates.append({"lanes": lanes, "furnaces": 2 * lanes, "ideal_lower_bound_gt": optimistic,
                           "model": forecast, "budget_ok": budget_ok,
                           "possible_within_deadline": budget_ok and optimistic <= order["deadline_gt"],
                           "model_meets_deadline": budget_ok and forecast["last_gt"] <= order["deadline_gt"]})
    choice = next((candidate for candidate in candidates if candidate["model_meets_deadline"]), None)
    possible = any(candidate["possible_within_deadline"] for candidate in candidates)
    result = {"case": case, "profile": rules["profile"], "order": order, "candidates": candidates,
              "status": "FEASIBLE_MODEL" if choice else "UNKNOWN" if possible else "UNSAT",
              "scope": "one or two matched serial furnace pairs, common external chests, no other machine types",
              "selected": choice}
    fixture = {"name": case, "kind": "production_line", "order": order, "items": ITEMS,
               "rulesSha256": evidence.sha256(RULES)}
    if not choice:
        return fixture, result

    lanes = choice["lanes"]
    fault = transfer_fault(order["quantity"], lanes)
    fault_model = estimate(order["quantity"], lanes, rules, fault)
    burn_budget = math.ceil(order["quantity"] / lanes) * max(cook_a, cook_b) + 720
    fuel_per_port = lanes * (math.ceil(burn_budget / rules["fuel"]["burn_gt"]) + 1)
    build = structure(lanes)
    fixture.update({**build, "fuelPerPort": fuel_per_port, "quantity": order["quantity"], "fault": fault,
                    "ticks": fault_model["last_gt"] + 640})
    result.update({"fault_model": fault_model, "links": build["links"], "ports": build["ports"],
                   "placements": build["blocks"], "fuel_per_port": fuel_per_port,
                   "materials": dict(sorted(Counter(b["block"] for b in build["blocks"]).items()))})
    return fixture, result


def validate(directory, *, gradle, offline):
    plan = evidence.load_json(directory / "layout-result.json")
    if plan["selected"] is not None:
        arbiter_case.run_game_test(directory, gradle=gradle, offline=offline)
    return assess(directory)


def diagnose_transfers(samples, channels, containers):
    diagnoses = []
    for channel in channels:
        lane = channel["lane"]
        furnace = channel["furnaceA"]
        backlog = [row for row in samples if not row["transferEnabled"][lane] and row["stock"][furnace][1] > 0]
        if not backlog:
            continue
        first = backlog[0]["tick"]
        unlock = next((row["tick"] for row in samples if row["tick"] > first and row["transferEnabled"][lane]), None)
        diagnoses.append({"code": "TRANSFER_LOCKED_WITH_UPSTREAM_OUTPUT", "lane": lane,
                          "transfer": channel["middle"], "position": containers[channel["middle"]],
                          "first_observed_gt": first, "max_waiting_stone": max(row["stock"][furnace][1] for row in backlog),
                          "unlock_gt": unlock})
    return diagnoses


def read_native(directory):
    fixture_path = directory / "fixture.json"
    trace_path = directory / "game.jsonl"
    rows = [json.loads(line) for line in trace_path.read_bytes().splitlines()]
    header, = [row for row in rows if row["type"] == "header"]
    tests = ET.parse(directory / "gametest.xml").findall(".//testcase")
    checks = {
        "profile_and_fixture": (header["game"] == "1.20.1" and header["mods"] == evidence.EXPECTED_MODS
                                and header["design"] == CASE and header["fixtureSha256"] == evidence.sha256(fixture_path)),
        "native_gametest": len(tests) == 1 and not any(tests[0].find(tag) is not None for tag in ("failure", "error", "skipped")),
    }
    return header, rows, checks


def measure(fixture, plan, rows, suffix=""):
    checks = {}
    trials = {}
    quantity = plan["order"]["quantity"]
    deadline = plan["order"]["deadline_gt"]
    ports = fixture["ports"]
    input_nodes = set(ports["source"] + ports["fuelA"] + ports["fuelB"])
    fault = fixture["fault"]
    expected_states = {b["id"]: {"block": b["block"], "properties": b["states"]} for b in fixture["blocks"]}
    for mode in ("normal", "blocked"):
        label = mode + suffix
        placed, = [r for r in rows if r.get("mode") == label and r["type"] == "placements"]
        samples = [r for r in rows if r.get("mode") == label and r["type"] == "sample"]
        initial, final = samples[0], samples[-1]
        checks[f"placed:{mode}"] = placed["blocks"] == expected_states and placed["portsAccessible"]
        checks[f"clock:{mode}"] = (initial["tick"] == 0 and final["tick"] == fixture["ticks"]
                                 and all(a["tick"] < b["tick"] for a, b in zip(samples, samples[1:]))
                                 and all(r["worldTick"] - r["tick"] == initial["worldTick"] for r in samples))
        input_contents = {role: [sum(initial["stock"][n][index] for n in ports[role]) for index in range(5)]
                          for role in ("source", "fuelA", "fuelB")}
        checks[f"single_external_load:{mode}"] = (input_contents["source"] == [quantity, 0, 0, 0, 0]
                                                 and all(input_contents[role] == [0, 0, 0, fixture["fuelPerPort"], 0]
                                                         for role in ("fuelA", "fuelB"))
                                                 and all(not any(cell) for node, cell in initial["stock"].items()
                                                         if node not in input_nodes))
        checks[f"mass_balance:{mode}"] = all(
            r["stock"].keys() == fixture["containers"].keys()
            and sum(sum(cell[:3]) for cell in r["stock"].values()) == quantity
            and all(cell[4] == 0 for cell in r["stock"].values()) for r in samples)
        counts = [(r["tick"], sum(r["stock"][node][2] for node in ports["output"])) for r in samples]
        first = next((tick for tick, count in counts if count > 0), None)
        last = next((tick for tick, count in counts if count == quantity), None)
        checks[f"delivery:{mode}"] = counts[-1][1] == quantity and all(a[1] <= b[1] for a, b in zip(counts, counts[1:]))
        checks[f"lock_readback:{mode}"] = all(
            r["transferEnabled"][lane] == (mode == "normal" or lane != fault["lane"] or not fault["start_gt"] <= r["tick"] < fault["end_gt"])
            for r in samples for lane in range(len(fixture["channels"])))
        forecast = plan["selected"]["model"] if mode == "normal" else plan["fault_model"]
        trials[mode] = {"first_gt": first, "last_gt": last, "delivered": counts[-1][1],
                        "received_by_deadline": max(count for tick, count in counts if tick <= deadline),
                        "model_last_gt": forecast["last_gt"], "last_error_gt": last - forecast["last_gt"] if last is not None else None}
        diagnoses = diagnose_transfers(samples, fixture["channels"], fixture["containers"])
        if mode == "normal":
            checks["normal_transfer_diagnosis_clear"] = not diagnoses
        if mode == "blocked":
            affected = [r for r in samples if not r["transferEnabled"][fault["lane"]]]
            diagnosis = diagnoses[0] if len(diagnoses) == 1 else None
            trials[mode]["diagnosis"] = diagnosis
            checks["localized_backlog"] = diagnosis is not None and diagnosis["lane"] == fault["lane"]
            unlocked = diagnosis["unlock_gt"] if diagnosis else None
            checks["recovered_same_batch"] = last is not None and unlocked is not None and last > unlocked
            independent = [lane for lane in fixture["channels"] if lane["lane"] != fault["lane"]]
            if independent:
                moving = next((r["tick"] for r in affected if any(r["stock"][lane["outletHopper"]][2] > 0
                                                                 for lane in independent)), None)
                checks["independent_lane_continued"] = moving is not None
                trials[mode]["first_unblocked_lane_output_during_fault_gt"] = moving
    normal = trials["normal"]
    checks["normal_deadline"] = normal["last_gt"] is not None and normal["last_gt"] <= deadline
    if normal["last_gt"] is not None:
        checks["ideal_bound"] = normal["last_gt"] >= plan["selected"]["ideal_lower_bound_gt"]
    return checks, trials


def assess(directory):
    fixture = evidence.load_json(directory / "fixture.json")
    plan = evidence.load_json(directory / "layout-result.json")
    expected_fixture, expected_plan = prepare(CASE, fixture["order"])
    if (fixture, plan) != (expected_fixture, expected_plan):
        raise ValueError("The saved order, rules and layout no longer match the registered production planner")
    if not plan["selected"]:
        report = {"status": plan["status"], "game_test": "NOT_RUN", "order": plan["order"], "candidates": plan["candidates"]}
        evidence.write_json(directory / "report.json", report)
        return report

    header, rows, native_checks = read_native(directory)
    checks, trials = measure(fixture, plan, rows)
    checks = {**native_checks, **checks}
    ports = fixture["ports"]
    report = {"status": "PASS" if all(checks.values()) else "FAIL", "order": plan["order"], "checks": checks,
              "furnaces": plan["selected"]["furnaces"], "trials": trials, "header": header,
              "trace_sha256": evidence.sha256(directory / "game.jsonl")}
    if report["status"] == "PASS":
        litematic.export(directory / BLUEPRINT, "MCE Smooth Stone Line", fixture["blocks"],
                        "Verified Java 1.20.1 smooth stone line. See build.json for ports and minimum corner.")
        minimum = [min(block["pos"][axis] for block in fixture["blocks"]) for axis in range(3)]
        build = {"profile": plan["profile"], "order": plan["order"], "relative_minimum": minimum,
                 "ports": {role: [fixture["containers"][node] for node in nodes] for role, nodes in ports.items()},
                 "lanes": fixture["channels"], "links": fixture["links"], "materials": plan["materials"],
                 "coal_per_input": fixture["fuelPerPort"], "fixture_sha256": header["fixtureSha256"],
                 "blueprint_sha256": evidence.sha256(directory / BLUEPRINT)}
        evidence.write_json(directory / SIDECAR, build)
        report["build"] = {"blueprint": BLUEPRINT, "sidecar": SIDECAR, "sha256": build["blueprint_sha256"]}
    evidence.write_json(directory / "report.json", report)
    return report


def summarize(report):
    return {key: value for key, value in report.items() if key in {"status", "order", "furnaces", "trials", "build", "candidates"}}


def describe(report, directory=None):
    suffix = f". {directory}" if directory else ""
    if "trials" not in report:
        return f"{report['status']} in the declared furnace layouts{suffix}"
    normal, blocked = (report["trials"][mode] for mode in ("normal", "blocked"))
    return (f"{report['status']} {report['furnaces']} furnaces, {normal['delivered']} delivered by {normal['last_gt']} GT; "
            f"after transfer fault {blocked['delivered']} by {blocked['last_gt']} GT{suffix}")
