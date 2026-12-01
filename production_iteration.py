"""Resume a native local search over production-line layouts and keep the measured frontier."""

import hashlib
import json
import subprocess
from collections import Counter

import arbiter_case
import evidence
import iteration
import litematic
import production_line


BASELINE = "double-wall"
COLLECTORS = ("double", "merge0", "merge1")
MOUNTS = ("wall", "top")
FILES = ("fixture.json", "layout-result.json", "game.jsonl", "gametest.xml")
SITES = [
    {"mode": "normal", "origin": [98, 96, 98]},
    {"mode": "blocked", "origin": [162, 96, 98]},
    {"mode": "normal-repeat", "origin": [175, 96, 162]},
    {"mode": "blocked-repeat", "origin": [111, 96, 162]},
]
OBJECTIVES = {"blocks": -1, "horizontal_area": -1, "output_slots": 1, "first_gt": -1,
              "last_gt": -1, "recovered_last_gt": -1, "fault_on_time": 1}
WIDTH = 2
CHECKPOINT = "iteration.json"


def save_json(path, value):
    pending = path.with_name(path.name + ".tmp")
    evidence.write_json(pending, value)
    pending.replace(path)


def footprint(blocks):
    return ((max(b["pos"][0] for b in blocks) - min(b["pos"][0] for b in blocks) + 1)
            * (max(b["pos"][2] for b in blocks) - min(b["pos"][2] for b in blocks) + 1))


def variant(order, name):
    collector, mount = name.split("-")
    if collector not in COLLECTORS or mount not in MOUNTS:
        raise ValueError(f"Unknown production architecture: {name}")
    fixture, plan = production_line.prepare(production_line.CASE, order)
    if not plan["selected"]:
        raise ValueError(f"The initial production planner has no feasible model: {plan['status']}")
    lanes = plan["selected"]["lanes"]
    indexed = {b["id"]: b for b in fixture["blocks"]}
    if collector != "double":
        if lanes != 2:
            raise ValueError("Collector merge requires two furnace lanes")
        keep = int(collector[-1])
        other = 1 - keep
        removed = f"output{other}"
        fixture["blocks"].remove(indexed[removed])
        fixture["containers"].pop(removed)
        indexed[f"output{keep}"]["states"]["type"] = "single"
        indexed[f"out-hopper{other}"]["states"]["facing"] = "west" if keep == 0 else "east"
        fixture["ports"]["output"] = [f"output{keep}"]
        fixture["links"] = [link for link in fixture["links"] if removed not in link.get("members", [])]
        for link in fixture["links"]:
            if link.get("to") == removed:
                link["to"] = f"out-hopper{keep}"
    if mount == "top":
        for channel in fixture["channels"]:
            lever = indexed[channel["lever"]]
            position = [channel["lane"], 4, -1]
            lever["pos"] = position
            lever["states"]["face"] = "floor"
            channel["leverPos"] = position
    fixture["sites"] = SITES
    plan.update({"architecture": name, "links": fixture["links"], "ports": fixture["ports"], "placements": fixture["blocks"],
                 "materials": dict(sorted(Counter(b["block"] for b in fixture["blocks"]).items()))})
    return fixture, plan


def route_tail(fixture, rows):
    """Last witnessed smooth stone in each outlet path, used only to order experiments."""
    result = {}
    for site in SITES:
        mode = site["mode"]
        samples = [r for r in rows if r.get("mode") == mode and r["type"] == "sample"]
        last = {channel["lane"]: max((r["tick"] for r in samples if r["stock"][channel["outletHopper"]][2]), default=-1)
                for channel in fixture["channels"]}
        result[mode] = [lane for lane, tick in last.items() if tick >= 0 and tick == max(last.values())]
    return result


def evaluate(directory, order, name):
    fixture, plan = variant(order, name)
    stored = (evidence.load_json(directory / "fixture.json"), evidence.load_json(directory / "layout-result.json"))
    if stored != (fixture, plan):
        raise ValueError(f"Recorded layout or comparison protocol changed for {name}")
    _, rows, checks = production_line.read_native(directory)
    placements = [r for r in rows if r["type"] == "placements"]
    checks["comparison_sites"] = ([{"mode": row["mode"], "origin": row["origin"]} for row in placements] == SITES)
    paired = []
    for suffix in ("", "-repeat"):
        trial_checks, trials = production_line.measure(fixture, plan, rows, suffix)
        checks.update({f"{key}{suffix}": value for key, value in trial_checks.items()})
        paired.append(trials)
    passed = all(checks.values())
    metrics = {}
    if passed:
        metrics = {"blocks": [len(fixture["blocks"])], "horizontal_area": [footprint(fixture["blocks"])],
                   "output_slots": [27 * len(fixture["ports"]["output"])],
                   "first_gt": [pair["normal"]["first_gt"] for pair in paired],
                   "last_gt": [pair["normal"]["last_gt"] for pair in paired],
                   "recovered_last_gt": [pair["blocked"]["last_gt"] for pair in paired],
                   "fault_on_time": [pair["blocked"]["received_by_deadline"] for pair in paired]}
    return {"status": "PASS" if passed else "FAIL", "metrics": metrics,
            "failed_checks": [key for key, value in checks.items() if not value], "tail_lanes": route_tail(fixture, rows),
            "paired_trials": paired}


def proof_hashes(directory):
    return {name: evidence.sha256(directory / name) for name in FILES}


def recorded(root, order, name):
    for attempt in sorted((root / "measurements" / name).glob("attempt-*")):
        receipt = attempt / "receipt.json"
        if not receipt.is_file():
            continue
        if evidence.load_json(receipt) != proof_hashes(attempt):
            raise ValueError(f"Changed replay evidence for {name}: {attempt}")
        return {**evaluate(attempt, order, name), "evidence": attempt.relative_to(root).as_posix()}
    return None


def collect(root, order, name, gradle, offline):
    if recorded(root, order, name):
        return
    parent = root / "measurements" / name
    attempt = parent / f"attempt-{len(list(parent.glob('attempt-*'))) + 1:03d}"
    attempt.mkdir(parents=True, exist_ok=False)
    fixture, plan = variant(order, name)
    evidence.write_json(attempt / "fixture.json", fixture)
    evidence.write_json(attempt / "layout-result.json", plan)
    try:
        arbiter_case.run_game_test(attempt, gradle=gradle, offline=offline, temporary_world=True)
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        (attempt / "error.txt").write_text(str(error), encoding="utf-8")
        return
    evaluate(attempt, order, name)
    save_json(attempt / "receipt.json", proof_hashes(attempt))


def propose(order, measured, archive, incumbent):
    fixture, _ = variant(order, BASELINE)
    candidates = {}
    preferred = [incumbent, *(item for item in archive if item != incumbent)]
    bridges = [name for name, result in measured.items() if result and result["status"] == "PASS" and name not in preferred]
    for name in preferred + bridges:
        collector, mount = name.split("-")
        if len(fixture["channels"]) == 2:
            tail = Counter(lane for lanes in measured[name]["tail_lanes"].values() for lane in lanes)
            variants = [f"{choice}-{mount}" for choice in sorted(COLLECTORS, key=lambda choice: (
                choice != "double", -tail[int(choice[-1])] if choice != "double" else 0, choice)) if choice != collector]
            for challenger in variants:
                candidates.setdefault(challenger, {"id": challenger, "parent": name, "edit": "output_route"})
        other_mount = "wall" if mount == "top" else "top"
        challenger = f"{collector}-{other_mount}"
        candidates.setdefault(challenger, {"id": challenger, "parent": name, "edit": "lever_mount"})
    pending = [value for key, value in candidates.items() if key not in measured]
    return sorted(pending, key=lambda value: (value["parent"] in bridges, value["edit"] != "output_route"))[:WIDTH]


def setup(order):
    order = production_line.order_input(order)
    fixture, plan = variant(order, BASELINE)
    fingerprint = json.dumps([fixture, plan, OBJECTIVES, WIDTH], sort_keys=True).encode("utf-8")
    return {"version": 1, "order": order, "protocol_sha256": hashlib.sha256(fingerprint).hexdigest(), "rounds": []}


def review(root):
    session = evidence.load_json(root / CHECKPOINT)
    order = session["order"]
    if {**session, "rounds": []} != setup(order):
        raise ValueError("The saved design order or comparison protocol is no longer compatible")
    measured = {BASELINE: recorded(root, order, BASELINE)}
    incumbent = BASELINE if measured[BASELINE] and measured[BASELINE]["status"] == "PASS" else None
    rounds = []
    for scheduled in session["rounds"]:
        archive = iteration.frontier(measured, OBJECTIVES)
        if incumbent is None or any(result is None for result in measured.values()) or scheduled != propose(order, measured, archive, incumbent):
            raise ValueError("The iteration journal does not match its measured ancestry")
        before = incumbent
        decisions = []
        results = {entry["id"]: recorded(root, order, entry["id"]) for entry in scheduled}
        complete = all(result is not None for result in results.values())
        for entry in scheduled:
            name = entry["id"]
            result = results[name]
            measured[name] = result
            old = incumbent
            decision = iteration.compare(result, measured[old], OBJECTIVES)
            parent_comparison = iteration.compare(result, measured[entry["parent"]], OBJECTIVES)
            if complete and decision["relation"] == "BETTER":
                incumbent = name
            decisions.append({**entry, "against": old, **decision, "adopted": incumbent == name,
                              "parent_comparison": parent_comparison})
        rounds.append({"before": before, "after": incumbent, "complete": complete, "decisions": decisions})
    archive = iteration.frontier(measured, OBJECTIVES)
    complete = incumbent and all(result is not None for result in measured.values())
    next_candidates = propose(order, measured, archive, incumbent) if complete else []
    status = ("READY" if next_candidates else "SEARCH_EXHAUSTED") if complete else "NEEDS_EVIDENCE"
    if measured[BASELINE] and measured[BASELINE]["status"] == "FAIL":
        status = "BASELINE_FAILED"
    return {"status": status, "order": order, "baseline": BASELINE, "incumbent": incumbent, "frontier": archive,
            "objectives": {name: "min" if sign < 0 else "max" for name, sign in OBJECTIVES.items()},
            "measurements": measured, "rounds": rounds, "next_candidates": next_candidates}


def export(root, report):
    name = report["incumbent"]
    if name:
        fixture, plan = variant(report["order"], name)
        path = root / "incumbent.litematic"
        litematic.export(path, f"MCE {name}", fixture["blocks"], "Verified under the recorded iteration order and paired GameTest sites.")
        minimum = [min(block["pos"][axis] for block in fixture["blocks"]) for axis in range(3)]
        build = {"name": name, "profile": plan["profile"], "order": plan["order"], "relative_minimum": minimum,
                 "ports": {role: [fixture["containers"][node] for node in nodes] for role, nodes in fixture["ports"].items()},
                 "lanes": fixture["channels"], "links": fixture["links"], "materials": plan["materials"],
                 "coal_per_input": fixture["fuelPerPort"], "evidence": report["measurements"][name]["evidence"],
                 "blueprint_sha256": evidence.sha256(path)}
        save_json(root / "incumbent-build.json", build)
    save_json(root / "report.json", report)


def advance(root, *, order, rounds, gradle, offline, resume):
    journal = root / CHECKPOINT
    if resume:
        report = review(root)
        session = evidence.load_json(journal)
        order = report["order"]
    else:
        session = setup(order)
        order = session["order"]
        save_json(journal, session)
        report = review(root)
    # Finish a partially collected round first. A receipt keeps verified trials from running again.
    for name, result in report["measurements"].items():
        if result is None:
            collect(root, order, name, gradle, offline)
    report = review(root)
    for _ in range(rounds):
        if report["status"] != "READY":
            break
        scheduled = report["next_candidates"]
        session["rounds"].append(scheduled)
        save_json(journal, session)
        for entry in scheduled:
            collect(root, order, entry["id"], gradle, offline)
        report = review(root)
    export(root, report)
    return report


def describe(report):
    return (f"{report['status']} after {len(report['rounds'])} rounds. "
            f"Incumbent: {report['incumbent']}. Measured frontier: {', '.join(report['frontier'])}")
