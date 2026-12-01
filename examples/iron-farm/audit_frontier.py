"""Compare the recommended farm's lowest receipt with each public control's highest valid receipt."""

import argparse
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import iron_farm


RUNS = ("iron-farm-before-collector", "iron-farm-collector-iteration", "iron-farm")
CANDIDATE = "band-slim-catch"
PUBLIC = ("rays", "jux", "bigbooty")


def audit(root):
    rows = {name: [] for name in (CANDIDATE, *PUBLIC)}
    costs = {}
    expected_build = iron_farm.farm(*iron_farm.INTERNAL[CANDIDATE])
    for run in RUNS:
        directory = root / run
        report = iron_farm.assess(directory, write_report=False)
        fixture = json.loads((directory / "fixture.json").read_bytes())
        if (report["status"] != "PASS" or report["measurement_ticks"] != [24_000, 96_000]
                or fixture["startDay"] != 11_000 or report["header"]["worldSeed"] != 0):
            raise ValueError(f"Expected a valid 72,000-tick measurement in {run}")
        if fixture["specimens"].get(CANDIDATE, expected_build) != expected_build:
            raise ValueError(f"Different recommended geometry in {run}")
        for trial, result in report["trials"].items():
            layout = result["layout"]
            if layout not in rows:
                continue
            stats = report["layouts"][layout]
            cost = (stats["horizontal_area"], stats["placements"])
            if costs.setdefault(layout, cost) != cost:
                raise ValueError(f"Different dimensions or materials for {layout} in {run}")
            rows[layout].append({"run": run, "trial": trial, "iron": result["iron"],
                                 "operational": result["operational"]})

    if any(not result["operational"] for result in rows[CANDIDATE]):
        raise ValueError("The recommended layout had a failed repeat")
    qualified = {name: [result["iron"] for result in results if result["operational"]]
                 for name, results in rows.items()}
    worst = min(qualified[CANDIDATE])
    scores = {name: {"iron": worst if name == CANDIDATE else max(qualified[name]),
                     "horizontal_area": costs[name][0], "placements": costs[name][1],
                     "operational_repeats": len(qualified[name]), "trials": rows[name]}
              for name in rows}
    points = {name: {**score, "operational": True} for name, score in scores.items()}
    dominance = iron_farm.nondominated(points, [("iron", 1), ("horizontal_area", -1), ("placements", -1)])
    return {"profile": "java-1.20.1", "iron_measure": "net outlet receipt over 72,000 game ticks",
            "method": "candidate minimum vs each control maximum among operational repeats",
            "scores": scores, "candidate": CANDIDATE, "dominating_public_designs": dominance[CANDIDATE]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence_root", type=Path, nargs="?", default=ROOT / "evidence")
    result = audit(parser.parse_args().evidence_root)
    print(json.dumps(result, indent=2))
    sys.exit(bool(result["dominating_public_designs"]))
