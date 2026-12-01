"""Create 6.0.6 behavior provider for a stock, loaded straight-shaft press station."""

import hashlib
import json
import subprocess
from collections import deque
from itertools import combinations
from pathlib import Path

import create_native
import evidence


PACK = Path(__file__).resolve().parent / "rule-packs" / "create-6.0.6"
CASES = ("create-press", "create-press-overload")
FACES = {
    "east": (1, 0, 0), "west": (-1, 0, 0),
    "up": (0, 1, 0), "down": (0, -1, 0),
    "south": (0, 0, 1), "north": (0, 0, -1),
}
AXES = {"x": {"east", "west"}, "y": {"up", "down"}, "z": {"north", "south"}}
OPPOSITE = {"east": "west", "west": "east", "up": "down", "down": "up",
            "south": "north", "north": "south"}


def shaft_faces(placement, definition):
    scheme = definition["shaft"]
    state = placement["state"]
    if scheme == "opposite_facing":
        return {OPPOSITE[state["facing"]]}
    if scheme == "axis":
        return AXES[state["axis"]]
    if scheme == "facing_axis":
        return next(pair for pair in AXES.values() if state["facing"] in pair)
    raise ValueError(f"Unsupported shaft rule: {scheme}")


def connect(placements, block_rules):
    indexed = {block["id"]: block for block in placements}
    if len(indexed) != len(placements):
        raise ValueError("Duplicate logical IDs in structure")
    positions = {tuple(block["position"]) for block in placements}
    if len(positions) != len(placements):
        raise ValueError("Duplicate block coordinates in structure")
    kinetic = {name: shaft_faces(block, block_rules[block["block"]])
               for name, block in indexed.items() if block["block"] in block_rules}
    links = []
    for first, second in combinations(kinetic, 2):
        here, there = (indexed[name]["position"] for name in (first, second))
        difference = tuple(to - start for to, start in zip(there, here))
        face = next((key for key, offset in FACES.items() if offset == difference), None)
        if face in kinetic[first] and OPPOSITE[face] in kinetic[second]:
            links.append({"type": "mechanical.rotation", "ends": [first, second],
                          "faces": [face, OPPOSITE[face]], "positions": [here, there]})
    return indexed, list(kinetic), links


def network(source, clutch, powered, links):
    visited = {source}
    reached = deque([source])
    blocked = []
    while reached:
        node = reached.popleft()
        for link in links:
            ends = link["ends"]
            if node not in ends:
                continue
            peer = ends[1] if node == ends[0] else ends[0]
            if peer in visited:
                continue
            if powered and node == clutch:
                blocked.append(link)
                continue
            visited.add(peer)
            reached.append(peer)
    return visited, blocked


def calculate(fixture, rules, profile):
    block_rules = rules["block_rules"]
    placements, kinetic, links = connect(fixture["placements"], block_rules)
    control = fixture["control"]
    target, switch = (placements[control[field]] for field in ("target", "source"))
    if target["block"] != "create:clutch" or switch["block"] != "minecraft:lever":
        raise ValueError("Press station control requires a lever and a clutch")
    if sum(abs(a - b) for a, b in zip(target["position"], switch["position"])) != 1:
        raise ValueError("Control lever does not neighbor the clutch")
    drive = fixture["shaft_source"]["id"]
    work = fixture["work"]["shaft"]
    drive_rule = block_rules[placements[drive]["block"]]
    rpm = drive_rule["active_abs_rpm"] if fixture["shaft_source"]["continuously_cranked"] else 0
    capacity = drive_rule["capacity_per_rpm"] * rpm
    if profile["config"]["block_stress_overrides"]:
        raise ValueError("Pack covers stock block stress settings")

    trials = {}
    for mode, signal in control["stimuli"].items():
        connected, blocked = network(drive, control["target"], signal > 0, links)
        members = {}
        for name in kinetic:
            block = placements[name]
            rate = rpm if name in connected else 0
            members[name] = {
                "position": block["position"],
                "block": block["block"],
                "theoretical_abs_rpm": rate,
                "capacity_su": capacity if name == drive else 0,
                "load_su": block_rules[block["block"]].get("impact_per_rpm", 0) * rate,
            }
        load = sum(member["load_su"] for member in members.values())
        overstressed = not profile["config"]["disable_stress"] and load > capacity
        for member in members.values():
            member["effective_abs_rpm"] = 0 if overstressed else member["theoretical_abs_rpm"]

        driven = members[work]
        state = "DRIVEN"
        if work not in connected:
            state = "CLUTCH_OPEN" if blocked else "DISCONNECTED"
        elif overstressed:
            state = "OVERSTRESSED"
        elif rpm == 0:
            state = "NO_INPUT"
        trials[mode] = {
            "state": state,
            "stop_signal": signal,
            "capacity_su": capacity,
            "load_su": load,
            "margin_su": capacity - load,
            "source_component": sorted(connected),
            "blocked_links": blocked,
            "members": members,
            "press_theoretical_abs_rpm": driven["theoretical_abs_rpm"],
            "press_effective_abs_rpm": driven["effective_abs_rpm"],
            "drive_effective_abs_rpm": members[drive]["effective_abs_rpm"],
        }
    return {"rotation_links": links, "control_link": {**control, "positions": [
        switch["position"], target["position"]]}, "trials": trials}


def requirements(fixture, analysis):
    run, stop = (analysis["trials"][phase] for phase in ("run", "stop"))
    running, stopped = (fixture["requirements"][phase] for phase in ("run", "stop"))
    return {
        running["id"]: run["press_effective_abs_rpm"] >= running["press_min_effective_abs_rpm"],
        stopped["id"]: (stop["press_effective_abs_rpm"] == stopped["press_effective_abs_rpm"]
                        and stop["drive_effective_abs_rpm"] == stopped["drive_effective_abs_rpm"]),
    }


def assets():
    profile = evidence.load_json(PACK / "profile.json")
    rules = evidence.load_json(PACK / "rules.json")
    station = evidence.load_json(PACK / "press-station.json")
    if any(document["profile_id"] != profile["id"] for document in (rules, station)):
        raise ValueError("Create profile, rule pack and fixture disagree")
    return profile, rules, station


def prepare(case):
    profile, rules, station = assets()
    placements = station["placements"]
    overlay = [station["load_overlay"]] if case == "create-press-overload" else []
    fixture = {"name": case, "profile_id": profile["id"], "rule_pack": rules["id"],
               "placements": placements + overlay, "added_blocks": overlay,
               **{key: station[key] for key in ("control", "shaft_source", "work", "requirements")}}
    analysis = calculate(fixture, rules, profile)
    checks = requirements(fixture, analysis)
    return fixture, {"status": "FEASIBLE" if all(checks.values()) else "INFEASIBLE",
                     "method": "fixed-structure settled shaft analysis",
                     "profile_id": profile["id"],
                     "requirements": checks,
                     **analysis}


def assess(directory):
    profile, rules, station = assets()
    fixture = evidence.load_json(directory / "fixture.json")
    if fixture["profile_id"] != profile["id"] or fixture["rule_pack"] != rules["id"]:
        raise ValueError("Replay artifact uses a different Create profile or rule pack")
    layout = calculate(fixture, rules, profile)
    checks = requirements(fixture, layout)
    failed = sorted(name for name, passed in checks.items() if not passed)
    expected = station["expected"][fixture["name"]]

    mismatches = []
    for phase, trial in layout["trials"].items():
        for field, value in expected[phase].items():
            if trial[field] != value:
                mismatches.append({"phase": phase, "field": field, "expected": value,
                                   "actual": trial[field]})
    if failed != expected["failed_requirements"]:
        mismatches.append({"field": "failed_requirements", "expected": expected["failed_requirements"],
                           "actual": failed})

    run = layout["trials"]["run"]
    overload = None
    if run["state"] == "OVERSTRESSED":
        added = [block["id"] for block in fixture["added_blocks"]]
        overload = {"constraint": fixture["requirements"]["run"]["id"],
                    "excess_su": -run["margin_su"],
                    "added_loads": {name: run["members"][name] for name in added},
                    "rule_ids": ["defaults", "network_sum", "stress_threshold"]}

    base_url = ("https://github.com/Creators-of-Create/Create/blob/"
                + profile["create"]["source_commit"] + "/")
    game = create_native.assess(directory, fixture, layout, profile)
    test = game if game is not None else {"status": "NOT_RUN", "reason": "No Forge server replay is attached to this run."}
    report = {
        "status": "PASS" if not mismatches and test["status"] != "FAIL" else "FAIL",
        "design": fixture["name"],
        "evidence_kind": "SOURCE_BACKED_MODEL_AND_FORGE_OBSERVATIONS" if "trials" in test else "SOURCE_BACKED_MODEL",
        "game_test": test,
        "profile": profile,
        "profile_sha256": hashlib.sha256(json.dumps(profile, sort_keys=True).encode("utf-8")).hexdigest(),
        "artifact_hashes": {"fixture.json": evidence.sha256(directory / "fixture.json"),
                            "rules.json": evidence.sha256(PACK / "rules.json"),
                            "press-station.json": evidence.sha256(PACK / "press-station.json")},
        "contract": {"status": "PASS" if not failed else "FAIL",
                     "requirements": checks, "failed_requirements": failed},
        "model_expectation_mismatches": mismatches,
        **layout,
        "overload": overload,
        "sources": {name: base_url + path for name, path in rules["sources"].items()},
        "scope": "Post-settling absolute speed and stress for a continuously cranked, single-source, "
                 "1:1 shaft. The work requirement measures drive availability at the press.",
    }
    evidence.write_json(directory / "report.json", report)
    return report


def validate(directory, *, gradle, offline, forge_server=None):
    if forge_server is not None:
        try:
            create_native.run(directory, forge_server, assets()[0])
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            evidence.write_json(directory / "native-incomplete.json", {"status": "NOT_RUN", "reason": str(error)})
    return assess(directory)


def summarize(report):
    return {"status": report["status"], "profile_sha256": report["profile_sha256"],
            "contract_status": report["contract"]["status"], "evidence_kind": report["evidence_kind"],
            "game_test_status": report["game_test"]["status"]}


def describe(report, directory=None):
    summary = summarize(report)
    suffix = f" {directory}" if directory is not None else ""
    return (f"{summary['status']} model, contract={summary['contract_status']}, "
            f"native={summary['game_test_status']}.{suffix}")
