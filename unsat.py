"""Certificates checked independently from the bounded path enumerator."""

from collections import deque

from board import JACKS
from protocol import PERIOD, DEADLINE


def combinational_certificate(fixture):
    witnesses = []
    for tick in (PERIOD + 110, 2 * PERIOD + 110):
        inputs = dict.fromkeys(fixture["inputs"], False)
        winner = (0, 0)
        last_change = 0
        granted_at = None
        for step in fixture["stimuli"]:
            at = step["tick"]
            if at >= tick:
                break
            prior = dict(inputs)
            inputs.update(step["values"])
            if inputs != prior:
                last_change = at
            if inputs["reset"]:
                winner = (0, 0)
                granted_at = None
            elif inputs["sample"] and not prior["sample"] and winner == (0, 0):
                if inputs["a"] or inputs["b"]:
                    winner = (1, 0) if inputs["a"] else (0, 1)
                    granted_at = at
        if granted_at is None or tick < granted_at + DEADLINE:
            raise ValueError("Missing authorization history at witness tick")
        witnesses.append({"tick": tick, "inputs": inputs, "held_since_after_tick": last_change,
                          "stable_for_ticks": tick - last_change, "required_output": winner})

    settle_bound = 18
    if (witnesses[0]["inputs"] != witnesses[1]["inputs"]
            or witnesses[0]["required_output"] == witnesses[1]["required_output"]
            or any(row["stable_for_ticks"] <= settle_bound for row in witnesses)):
        raise ValueError("The histories do not contradict a stateless implementation")
    return {
        "status": "UNSAT",
        "scope": {"state": "none", "feedback": "none", "time_dependence": "none",
                  "settling_bound_ticks": settle_bound,
                  "environment": "same fixed external context for both histories"},
        "witnesses": witnesses,
        "reason": "A settled combinational circuit must return a single output for the same four inputs.",
    }


def cut_layout(holdout):
    z0, z1 = holdout["corridors"]["a"]["z"]
    cut = [(3, z) for z in range(z0, z1 + 1)]
    keepout = sorted(set(map(tuple, holdout["keepout"])) | set(cut))
    return {**holdout, "name": "sealed_a_corridor", "keepout": keepout}


def geometric_certificate(spec):
    """Use a relaxed graph. Failure even without the solver's extra constraints is sufficient."""
    x0, x1 = spec["corridors"]["a"]["x"]
    z0, z1 = spec["corridors"]["a"]["z"]
    available = {(x, z) for x in range(x0, x1 + 1) for z in range(z0, z1 + 1)}
    available.difference_update(map(tuple, spec["keepout"]))
    start, end = tuple(spec["ports"]["a"]), JACKS["a"]
    if start not in available or end not in available:
        raise ValueError("Cut example must leave both endpoints unblocked")
    seen = {start}
    queue = deque([start])
    while queue:
        x, z = queue.popleft()
        for candidate in ((x - 1, z), (x + 1, z), (x, z - 1), (x, z + 1)):
            if candidate in available and candidate not in seen:
                seen.add(candidate)
                queue.append(candidate)
    if end in seen:
        raise ValueError("No disconnection in the relaxed planar graph")
    return {
        "status": "UNSAT",
        "port": "a",
        "scope": "Four-neighbor planar paths inside the declared corridor minus keep-out cells",
        "start": start,
        "jack": end,
        "reachable": sorted(seen),
        "reason": "The jack is unreachable even after removing length and signal-isolation constraints.",
    }
