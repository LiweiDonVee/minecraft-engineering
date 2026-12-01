"""Compare verified designs without trading one protected measure for another."""


def compare(candidate, incumbent, objectives):
    if candidate is None or incumbent is None:
        return {"relation": "UNMEASURED", "deltas": {}}
    if candidate["status"] != "PASS" or incumbent["status"] != "PASS":
        return {"relation": "CONTRACT_FAILED", "deltas": {}}
    deltas = {}
    better = worse = False
    for key, direction in objectives.items():
        observed = candidate["metrics"].get(key, [])
        original = incumbent["metrics"].get(key, [])
        if not observed or len(observed) != len(original) or None in observed or None in original:
            return {"relation": "UNMEASURED", "deltas": {}}
        delta = [a - b for a, b in zip(observed, original)]
        deltas[key] = delta
        better |= any(change * direction > 0 for change in delta)
        worse |= any(change * direction < 0 for change in delta)
    relation = "TRADEOFF" if better and worse else "BETTER" if better else "WORSE" if worse else "EQUIVALENT"
    return {"relation": relation, "deltas": deltas}


def frontier(measured, objectives):
    feasible = [name for name, result in measured.items() if compare(result, result, objectives)["relation"] == "EQUIVALENT"]
    return [name for name in feasible if not any(other != name and compare(measured[other], measured[name], objectives)["relation"] == "BETTER"
                                                for other in feasible)]
