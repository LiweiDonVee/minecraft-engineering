"""Diagnose two-row fuel intake with interventions before choosing design variables."""

import json
import math
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

import arbiter_case
import evidence


CASES = ("furnace-feed-a", "furnace-feed-b", "furnace-feed-c")
EXAMPLES = Path(__file__).resolve().parent / "examples" / "furnace-feed"
ROWS = ("west", "east")
DIRECTIONS = {"west": (-1, 0, 0), "east": (1, 0, 0), "north": (0, 0, -1), "south": (0, 0, 1), "down": (0, -1, 0)}
SAMPLE_FIELDS = {"tick", "worldTick", "offered", "crossed", "sourceRemaining", "inTransit", "fuel", "enabled",
                 "pickupBuffered", "loose", "drainOpen", "feeders"}
BASELINE = (
    ("as-built", "both", "supply the installed path with both receiving hoppers open"),
    ("west-only", "west", "hold the entry path and timing fixed, lock only the east receiver"),
    ("east-only", "east", "hold the entry path and timing fixed, lock only the west receiver"),
    ("direct", "direct", "supply both receiving hoppers directly to check the furnace fuel ports"),
    ("inlet-only", "inlet", "give the inlet an empty destination and count pieces crossing it"),
)


def validate_request(request):
    goal = request["goal"]
    fixture = request["fixture"]
    target = goal["fuel_per_row"]
    if request["profile"] != "java-1.20.1" or fixture["fuel"] != "minecraft:coal":
        raise ValueError("This fixture uses Java 1.20.1 and coal.")
    if set(target) != set(ROWS) or not all(type(value) is int and 0 < value <= 64 for value in target.values()):
        raise ValueError("Set a positive fuel target up to one stack for each row.")
    if type(goal["window_gt"]) is not int or not 16 <= goal["window_gt"] <= 1_000:
        raise ValueError("Set a window of 16 to 1,000 game ticks.")
    if type(fixture["offered_pieces"]) is not int or not 1 <= fixture["offered_pieces"] <= 64:
        raise ValueError("Use between one and 64 offered pieces in this fixture.")
    if fixture["inlet"]["hopper_count"] not in (0, 1, 2):
        raise ValueError("This fixture models a timed input or one or two hopper inlets.")
    if type(fixture["inlet"]["launch_period_gt"]) is not int or fixture["inlet"]["launch_period_gt"] < 1:
        raise ValueError("Use a positive launch period.")
    facing = fixture.get("receiver_facing", {})
    if not isinstance(facing, dict) or set(facing) - set(ROWS) or set(facing.values()) - set(DIRECTIONS):
        raise ValueError("Receiver facing must map a row to a native hopper direction.")


def make_probe(request, name, routing, purpose, *, block=None, feeders=None, drain=False, receiver_facing=None):
    fixture = request["fixture"]
    return {
        "id": name, "routing": routing, "purpose": purpose,
        "entryBlock": block if block is not None else fixture["entry_block"],
        "feeders": feeders if feeders is not None else fixture["inlet"]["hopper_count"],
        "drainAfterLast": drain,
        **({"receiverFacing": receiver_facing} if receiver_facing else {}),
    }


def make_fixture(case, request, phase, probes):
    return {"name": case, "kind": "furnace_feed", "phase": phase, "request": request, "probes": probes}


def formulate(case, request):
    validate_request(request)
    probes = [make_probe(request, key, routing, purpose) for key, routing, purpose in BASELINE]
    reported = request["reported_observation"]
    question = ("Can the starved row receive fuel through the existing entry, and how much crosses the inlet?"
                if reported["one_row_starved"] and reported["other_row_receives_fuel"]
                else "Where does offered fuel cease to reach the requested rows?")
    plan = {
        "status": "CANDIDATES", "profile": request["profile"], "requirements": request["goal"],
        "reported_observation": reported, "probes": probes, "question": question,
        "comparison": "Compare the original path, isolated receivers, direct delivery and an unblocked inlet.",
    }
    return make_fixture(case, request, "diagnosis", probes), plan


def prepare(case):
    if case not in CASES:
        raise ValueError(f"Unknown furnace feed case {case}")
    return formulate(case, evidence.load_json(EXAMPLES / f"{case}.json"))


def buffered_stall_gt(trace, side):
    last = trace[-1]
    count = last["pickupBuffered"][side]
    if not count or not last["enabled"][side]:
        return 0
    stalled_since = last["tick"]
    for sample in reversed(trace[:-1]):
        if (not sample["enabled"][side] or sample["pickupBuffered"][side] != count
                or sample["fuel"][side] != last["fuel"][side]):
            break
        stalled_since = sample["tick"]
    return last["tick"] - stalled_since


def read_game(directory, fixture):
    game_path = directory / "game.jsonl"
    by_probe = defaultdict(list)
    ports = {}
    applications = []
    header, warmed, catalog = {}, {}, None
    try:
        events = [json.loads(line) for line in game_path.read_text(encoding="utf-8").splitlines()]
    except (OSError, ValueError):
        events = []
    for event in events:
        event_type = event.get("type")
        if event_type == "header":
            header = event
        elif event_type == "catalog":
            catalog = event
        elif event_type == "ready":
            warmed = event
        elif event_type == "receiver_ports":
            ports[event.get("id")] = event.get("ports")
        elif event_type == "patch_application":
            applications.append(event)
        elif event_type == "sample":
            by_probe[event.get("id")].append(event)
    try:
        cases = ET.parse(directory / "gametest.xml").findall(".//testcase")
    except (OSError, ET.ParseError):
        cases = []
    checks = {
        "fixture_binding": header.get("fixtureSha256") == evidence.sha256(directory / "fixture.json")
                           and header.get("design") == fixture["name"] and header.get("phase") == fixture["phase"],
        "profile": header.get("game") == "1.20.1" and header.get("dimension") == "minecraft:overworld"
                   and header.get("mods") == evidence.EXPECTED_MODS,
        "native_gametest": len(cases) == 1 and not any(cases[0].find(tag) is not None for tag in ("failure", "error", "skipped")),
        "entity_ticking": warmed.get("allRigsTicking") is True,
        "expected_probes": set(by_probe) == {probe["id"] for probe in fixture["probes"]},
    }
    steps = {}
    window = fixture["request"]["goal"]["window_gt"]
    for probe in fixture["probes"]:
        probe_id = probe["id"]
        trace = by_probe[probe_id]
        if not trace or any(SAMPLE_FIELDS - row.keys() for row in trace):
            checks[f"ledger:{probe_id}"] = False
            continue
        last = trace[-1]
        first_bounds = next((row["itemXBounds"] for row in trace if "itemXBounds" in row), None)
        releases = [(row["tick"], row["crossed"] - before["crossed"])
                    for before, row in zip(trace, trace[1:]) if row["crossed"] > before["crossed"]]
        checks[f"ledger:{probe_id}"] = (
            [row["tick"] for row in trace] == list(range(window + 1))
            and all(row["worldTick"] == trace[0]["worldTick"] + row["tick"] for row in trace)
            and all(row["offered"] == row["sourceRemaining"] + row["inTransit"] + sum(row["fuel"].values())
                    and row["crossed"] == row["offered"] - row["sourceRemaining"]
                    and row["feeders"] == probe["feeders"] for row in trace)
            and all(row["crossed"] >= before["crossed"] and
                    all(row["fuel"][key] >= before["fuel"][key] for key in ROWS)
                    for before, row in zip(trace, trace[1:])))
        if probe["routing"] in ROWS:
            checks[f"isolation:{probe_id}"] = all(row["enabled"] == {
                key: key == probe["routing"] for key in ROWS} for row in trace)
        if probe["routing"] in ("both", "direct"):
            checks[f"receivers_open:{probe_id}"] = all(all(row["enabled"][key] for key in ROWS) for row in trace)
        if probe["routing"] == "gated":
            checks[f"receiver_policy:{probe_id}"] = all(
                sum(row["enabled"].values()) == (2 if row["drainOpen"] else 1)
                and (not row["drainOpen"] or (probe["drainAfterLast"] and row["sourceRemaining"] == 0 and row["loose"] == 0))
                for row in trace)
        steps[probe_id] = {
            "offered": last["offered"], "crossed": last["crossed"],
            "source_remaining": last["sourceRemaining"], "in_transit": last["inTransit"],
            "fuel": last["fuel"], "first_item_x_bounds": first_bounds, "release_changes": releases,
            "measured_feed_hoppers": last["feeders"],
            "pickup_buffer_at_deadline": last["pickupBuffered"], "loose_at_deadline": last["loose"],
            "enabled_at_deadline": last["enabled"],
            "receivers_reopened_gt": next((row["tick"] for row in trace if row["drainOpen"]), None),
            "receiver_ports": ports.get(probe_id),
            "enabled_buffer_stall_gt": {key: buffered_stall_gt(trace, key) for key in ROWS},
        }
    return {"checks": checks, "steps": steps, "catalog": catalog, "header": header,
            "trace_sha256": evidence.sha256(game_path) if game_path.is_file() else None,
            "ready_game_test_tick": warmed.get("gameTestTick"),
            **({"patch_applications": applications} if applications else {})}


def meets(goal, fuel):
    return all(fuel[row] >= required for row, required in goal["fuel_per_row"].items())


def pickup_overlap(bounds, interval):
    return max(0, min(bounds[1], interval[1]) - max(bounds[0], interval[0]))


def geometry_options(request, catalog, item_bounds, starved=None):
    """Derive an interval from the missed pickup region, then query measured shapes."""
    if not catalog or not {"receiverX", "hopperAbove", "itemWidth", "contactFaces"} <= catalog.keys():
        return None
    at_x = catalog["receiverX"]
    pickup = catalog["hopperAbove"]
    domains = {key: (at_x[key] + pickup[0], at_x[key] + pickup[3]) for key in ROWS}
    width = catalog["itemWidth"]
    if item_bounds is None or width <= 0 or not math.isclose(item_bounds[1] - item_bounds[0], width):
        return None
    if starved is not None and pickup_overlap(item_bounds, domains[starved]) > 0:
        return None
    carrying = [row for row in ROWS if request["goal"]["fuel_per_row"][row] > 0]
    low = max(domains[row][0] - width for row in carrying)
    high = min(domains[row][1] for row in carrying)
    ranked = []
    for name in sorted(set(request["fixture"]["available_blocks"])):
        face = catalog["contactFaces"].get(name)
        if face is not None and low < face < high:
            score = min(pickup_overlap((face, face + width), domains[row]) for row in carrying)
            ranked.append({"block": name, "face_x": face, "min_overlap": score})
    ranked.sort(key=lambda entry: (-entry["min_overlap"], entry["block"]))
    return {"aim": "Keep both requested outlets within the observed item pickup frontier.",
            "receiver_intervals": domains, "observed_item_bounds": item_bounds,
            "contact_x_exclusive": [low, high], "candidates": ranked}


def receiver_discharge_probe(request, observations, shortage, cooldown):
    """Use the native direct-feed probe to isolate transfer beyond a pickup hopper."""
    base = observations["steps"]
    original = base["as-built"]
    direct = base["direct"]
    targets = request["goal"]["fuel_per_row"]
    demand = sum(targets.values())
    if len(shortage) != 1 or min(original["crossed"], base["inlet-only"]["crossed"]) < demand:
        return None
    row = shortage[0]
    other = next(side for side in ROWS if side != row)
    if (original["fuel"][row] != 0 or original["pickup_buffer_at_deadline"][row] == 0
            or direct["fuel"][row] != 0 or direct["pickup_buffer_at_deadline"][row] != targets[row]
            or direct["enabled_buffer_stall_gt"][row] < 2 * cooldown or direct["fuel"][other] < targets[other]):
        return None
    ports = direct["receiver_ports"]
    if not ports or original["receiver_ports"] != ports or row not in ports:
        return None
    port = ports[row]
    delta = tuple(furnace - hopper for hopper, furnace in zip(port.get("hopper", ()), port.get("furnace", ())))
    destination = next((facing for facing, offset in DIRECTIONS.items() if offset == delta and facing != "down"), None)
    if (destination is None or port.get("facing") not in DIRECTIONS or port["facing"] == destination
            or port.get("outletBlock") != "minecraft:air" or port.get("furnaceBlock") != "minecraft:furnace"):
        return None
    bounds = original["first_item_x_bounds"]
    geometry = geometry_options(request, observations["catalog"], bounds)
    if geometry is None:
        return None
    domains = geometry["receiver_intervals"]
    width = bounds[1] - bounds[0]
    overlap = pickup_overlap(bounds, domains[row])
    if any(pickup_overlap(bounds, interval) == 0 for interval in domains.values()):
        return None
    surface = next((option for option in geometry["candidates"]
                    if option["block"] != request["fixture"]["entry_block"]
                    and pickup_overlap((option["face_x"], option["face_x"] + width), domains[row]) > overlap), None)
    if surface is None:
        return None
    return {
        "status": "receiver_discharge_stalled", "row": row,
        "question": "Does turning only the stalled receiver toward the adjacent furnace restore delivery?",
        "reason": "Coal remains in the enabled receiver during direct feed; the observed outlet faces air.",
        "direct_stall_gt": direct["enabled_buffer_stall_gt"][row], "minimum_stall_gt": 2 * cooldown,
        "observed_port": port, "requested_facing": destination,
        "routing_control": surface, "receiver_intervals": domains,
    }


def diagnose(request, observations):
    if not all(observations["checks"].values()):
        return {"status": "inconclusive", "reason": "Native diagnostic samples or their bindings are incomplete or invalid."}
    goal = request["goal"]
    base = observations["steps"]
    original = base["as-built"]
    targets = goal["fuel_per_row"]
    reachable = {row: base[f"{row}-only"]["fuel"][row] > 0 for row in ROWS}
    ingress = base["inlet-only"]
    gate = ingress["measured_feed_hoppers"]
    shortage = [row for row in ROWS if original["fuel"][row] < targets[row]]
    zero_rows = sum(original["fuel"][row] == 0 for row in ROWS)
    reported = request["reported_observation"]
    result = {"status": "inconclusive", "missing_rows": shortage, "isolated_receivers_reached": reachable,
              "inlet_probe_kind": "native_hoppers_to_empty_barrels" if gate else "scripted_pulses",
              "inlet_through_empty_destination": ingress["crossed"], "inlet_queue_at_deadline": ingress["source_remaining"],
              "direct_fuel_probe": base["direct"]["fuel"],
              "reported_pattern_reproduced": ((zero_rows == 1) == reported["one_row_starved"]
                                              and (zero_rows < 2) == reported["other_row_receives_fuel"])}
    if not shortage:
        return {**result, "status": "already_meets_goal", "reason": "The as-built path met the measured goal."}
    cooldown = observations["header"].get("hopperTransferGt")
    if type(cooldown) is not int or cooldown <= 0:
        return {**result, "reason": "The native hopper transfer interval is missing."}
    if not meets(goal, base["direct"]["fuel"]):
        outlet = receiver_discharge_probe(request, observations, shortage, cooldown)
        if outlet is not None:
            return {**result, **outlet}
        return {**result, "reason": "Direct delivery failed, with insufficient evidence for an isolated receiver intervention."}
    budget = sum(targets.values())
    # Allow an initially eligible transfer at either end of the observation window.
    per_gate_bound = 1 + goal["window_gt"] // cooldown
    deltas = ingress["release_changes"]
    spaced_single_items = (len(deltas) >= 2 and all(change == 1 for _, change in deltas)
                           and all(b[0] - a[0] >= cooldown for a, b in zip(deltas, deltas[1:])))
    if (gate == 1 and budget > per_gate_bound and ingress["offered"] >= budget and ingress["source_remaining"] > 0
            and ingress["crossed"] <= per_gate_bound and spaced_single_items and all(reachable.values())):
        return {**result, "status": "shared_inlet_capacity",
                "question": "How many independent inlet transfers are needed before the deadline?",
                "reason": "The empty-destination inlet remained backlogged and its rate bound is below total demand.",
                "capacity_bound": per_gate_bound, "native_hopper_cooldown_gt": cooldown,
                "minimum_parallel_inlets": math.ceil(budget / per_gate_bound)}
    if ingress["crossed"] < budget:
        return {**result, "reason": "Enough fuel did not cross the inlet; collect a stronger source-side witness."}
    if all(reachable.values()):
        return {**result, "status": "receiver_competition",
                "question": "Can allocation timing meet both quotas without moving the receivers?",
                "reason": "Both isolated receivers accept fuel with the original path, while both-open misses a quota."}
    missed = [row for row in shortage if not reachable[row]]
    if len(missed) == 1 and sum(reachable.values()) == 1 and original["crossed"] >= budget:
        geometry = geometry_options(request, observations["catalog"], base[f"{missed[0]}-only"]["first_item_x_bounds"], missed[0])
        if geometry is not None:
            return {**result, "status": "missed_pickup_region",
                    "question": "Can a lateral contact change reach the missing row while preserving the other?",
                    "reason": "Direct delivery works, but the real item's X range misses the isolated starved receiver.",
                    "geometry": geometry}
    return {**result, "reason": "The probes do not resolve the missed delivery to a tested actuator."}


def verification_probes(request, finding):
    status = finding["status"]
    if status == "receiver_discharge_stalled":
        return [
            make_probe(request, "receiver-only", "both", "turn only the observed stalled receiver",
                       receiver_facing={finding["row"]: finding["requested_facing"]}),
            make_probe(request, "reroute-only", "both", "improve pickup overlap while keeping both receivers unchanged",
                       block=finding["routing_control"]["block"]),
        ]
    base = [make_probe(request, "same-layout-gated", "gated", "change receiver timing while holding the path fixed")]
    if status == "missed_pickup_region":
        for slot, candidate in enumerate(finding["geometry"]["candidates"][:2], 1):
            face = candidate["block"]
            base.append(make_probe(request, f"surface-{slot}-open", "both",
                                   "try the measured contact face with existing pickup timing", block=face))
            base.append(make_probe(request, f"surface-{slot}-gated", "gated",
                                   "gate arrivals, then reopen after the last pickup", block=face, drain=True))
        return base
    if status == "shared_inlet_capacity":
        if finding["minimum_parallel_inlets"] == 2:
            return [
                *base,
                make_probe(request, "two-inlets-gated", "gated",
                           "add one independent inlet and keep the path and receiver policy fixed", feeders=2),
                make_probe(request, "two-inlets-drain", "gated",
                           "use the same inlets and let both receiving hoppers finish after the last pickup",
                           feeders=2, drain=True),
            ]
        return base
    return [*base, make_probe(request, "same-layout-drain", "gated",
                            "keep the contact surface and reopen both hoppers for the final transfer",
                            drain=True)] if status == "receiver_competition" else []


def validate(directory, *, gradle, offline):
    arbiter_case.run_game_test(directory, gradle=gradle, offline=offline)
    first = evidence.load_json(directory / "fixture.json")
    request = first["request"]
    trial_data = read_game(directory, first)
    finding = diagnose(request, trial_data)
    checks = verification_probes(request, finding)
    if checks:
        next_run = directory / "verification"
        next_run.mkdir()
        evidence.write_json(next_run / "fixture.json", make_fixture(first["name"], request, "verification", checks))
        arbiter_case.run_game_test(next_run, gradle=gradle, offline=offline)
    return assess(directory)


def receiver_control_checks(original, trials, finding, goal):
    if not {"receiver-only", "reroute-only"} <= trials.keys():
        return {"both_controls_measured": False}
    repaired, rerouted = trials["receiver-only"], trials["reroute-only"]
    side = finding["row"]
    original_ports = original["receiver_ports"]
    port = original_ports[side]
    expected_ports = {**original_ports, side: {
        **port, "facing": finding["requested_facing"], "outlet": port["furnace"], "outletBlock": port["furnaceBlock"],
    }}
    original_bounds = original["first_item_x_bounds"]
    rerouted_bounds = rerouted["first_item_x_bounds"]
    domains = finding["receiver_intervals"]
    matching_supply = ("offered", "crossed", "source_remaining", "measured_feed_hoppers", "release_changes")
    return {
        "same_input": all(trial[key] == original[key] for trial in (repaired, rerouted) for key in matching_supply),
        "receiver_only_changes_one_port": repaired["receiver_ports"] == expected_ports,
        "receiver_only_keeps_path": repaired["first_item_x_bounds"] == original_bounds,
        "receiver_only_meets_goal": meets(goal, repaired["fuel"]),
        "reroute_keeps_ports": rerouted["receiver_ports"] == original_ports,
        "reroute_improves_pickup": bool(rerouted_bounds
            and pickup_overlap(rerouted_bounds, domains[side]) > pickup_overlap(original_bounds, domains[side])
            and all(pickup_overlap(rerouted_bounds, interval) > 0 for interval in domains.values())),
        "reroute_still_stalls": rerouted["fuel"][side] == 0 and rerouted["pickup_buffer_at_deadline"][side] > 0,
    }


def assess(directory, *, write_report=True):
    first = evidence.load_json(directory / "fixture.json")
    request = first["request"]
    initial = read_game(directory, first)
    expected_first, expected_plan = formulate(first["name"], request)
    plan_file = directory / "layout-result.json"
    plan_matches = first == expected_first and plan_file.is_file() and evidence.load_json(plan_file) == expected_plan
    finding = diagnose(request, initial)
    specs = verification_probes(request, finding)
    measured = []
    verified = None
    location = directory / "verification"
    if specs and (location / "fixture.json").is_file():
        on_disk = evidence.load_json(location / "fixture.json")
        expected = make_fixture(first["name"], request, "verification", specs)
        plan_matches &= on_disk == expected
        verified = read_game(location, expected)
        for candidate in specs:
            result = verified["steps"].get(candidate["id"])
            if result is not None:
                measured.append({**candidate, **result, "meets_goal": meets(request["goal"], result["fuel"])})
    verification_checks = verified["checks"] if verified is not None else ({"fixture_present": False} if specs else {})
    receiver_checks = None
    if finding["status"] == "receiver_discharge_stalled":
        receiver_checks = receiver_control_checks(initial["steps"]["as-built"], verified["steps"] if verified else {},
                                                  finding, request["goal"])
    proven = plan_matches and all(initial["checks"].values()) and all(verification_checks.values())
    if receiver_checks is not None:
        proven &= all(receiver_checks.values())
    eligible = [candidate for candidate in measured if proven and candidate["meets_goal"]]
    winner = min(eligible, key=lambda item: (
        item["feeders"], item["routing"] == "gated", item["drainAfterLast"],
        item["entryBlock"] != request["fixture"]["entry_block"]
    ), default=None)
    status = "INCONCLUSIVE"
    if proven and finding["status"] != "inconclusive":
        status = "PASS" if winner is not None or finding["status"] == "already_meets_goal" else "FAIL"
    report = {
        "status": status,
        "case": first["name"], "request": request, "plan_recomputed": plan_matches,
        "generated_hypothesis": finding, "native_baseline": {k: v for k, v in initial.items() if k != "catalog"},
        "native_candidate_comparison": measured,
        "verification_checks": verification_checks or None,
        "verification_trace_sha256": verified["trace_sha256"] if verified is not None else None,
        "winner": winner["id"] if winner is not None else None,
        "limits": [
            "The target measures a discrete handoff into idle furnace fuel slots by the deadline.",
            "GameTest supplies timed input for zero-inlet fixtures, applies receiver gates and moves coal with native collision.",
            "Inlet-hopper throughput, receiving-hopper inventories and furnace fuel slots are read from the actual game.",
            "Geometry screening and one-inlet upper bounds are formal calculations.",
        ],
    }
    if receiver_checks is not None:
        report["receiver_control_verification"] = {"status": "CONFIRMED" if proven else "INCONCLUSIVE", "checks": receiver_checks}
    if write_report:
        evidence.write_json(directory / "report.json", report)
    return report


def summarize(report):
    return {key: report[key] for key in ("status", "case", "generated_hypothesis", "winner")}


def describe(report, directory=None):
    cause = report["generated_hypothesis"]["status"]
    suffix = f". {directory}" if directory else ""
    return f"{report['status']} {cause}, selected {report['winner']}{suffix}"
