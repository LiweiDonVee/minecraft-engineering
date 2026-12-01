import shutil
import tempfile
import unittest
from pathlib import Path

import evidence
import iteration
import litematic
import production_iteration as production


ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "evidence" / "production-iteration"


class IterationPolicy(unittest.TestCase):
    def test_one_fast_observation_does_not_hide_regression_in_the_other(self):
        base = {"status": "PASS", "metrics": {"time": [140, 140], "capacity": [54]}}
        candidate = {"status": "PASS", "metrics": {"time": [120, 141], "capacity": [54]}}
        self.assertEqual(iteration.compare(candidate, base, {"time": -1, "capacity": 1})["relation"], "TRADEOFF")
        self.assertEqual(iteration.compare(candidate, base, {"time": -1, "missing": 1})["relation"], "UNMEASURED")
        incomplete = {"status": "PASS", "metrics": {"time": [120, None], "capacity": [54]}}
        self.assertEqual(iteration.compare(incomplete, base, {"time": -1})["relation"], "UNMEASURED")
        self.assertEqual(iteration.frontier({"a": base, "b": base}, {"time": -1, "capacity": 1}), ["a", "b"])

    def test_feasible_bridge_can_be_expanded_after_frontier_is_exhausted(self):
        order = evidence.load_json(ROOT / "examples/production/holdout.json")
        record = {"status": "PASS", "tail_lanes": {}}
        measured = {name: record for name in ("double-wall", "double-top", "merge0-wall", "merge1-wall")}
        scheduled = production.propose(order, measured, ["double-wall"], "double-wall")
        self.assertEqual({candidate["id"] for candidate in scheduled}, {"merge0-top", "merge1-top"})


class IterationEvidence(unittest.TestCase):
    def test_archived_rounds_recompute_and_match_the_exported_structure(self):
        report = production.review(ARCHIVE)
        self.assertEqual(report, evidence.load_json(ARCHIVE / "report.json"))
        self.assertEqual(report["rounds"][0]["after"], "double-wall")
        self.assertEqual(report["incumbent"], "double-top")
        first, winner = (report["measurements"][name] for name in ("double-wall", report["incumbent"]))
        self.assertEqual(first["metrics"]["horizontal_area"], [8])
        self.assertEqual(winner["metrics"]["horizontal_area"], [6])
        for axis in production.OBJECTIVES.keys() - {"horizontal_area"}:
            self.assertEqual(winner["metrics"][axis], first["metrics"][axis])
        fixture, _ = production.variant(report["order"], report["incumbent"])
        build = evidence.load_json(ARCHIVE / "incumbent-build.json")
        region, = litematic.load(ARCHIVE / "incumbent.litematic")["Regions"].values()
        expected = [{"pos": [value - offset for value, offset in zip(block["pos"], build["relative_minimum"])],
                     "block": block["block"], "states": block["states"]} for block in fixture["blocks"]]
        self.assertCountEqual(litematic.unpack_region(region), expected)

    def test_pending_round_does_not_promote_or_discard_the_initial_layout(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder)
            session = evidence.load_json(ARCHIVE / production.CHECKPOINT)
            session["rounds"] = session["rounds"][:2]
            evidence.write_json(target / production.CHECKPOINT, session)
            available = ("double-wall", *(entry["id"] for entry in session["rounds"][0]), "double-top")
            for name in available:
                shutil.copytree(ARCHIVE / "measurements" / name, target / "measurements" / name)
            partial = production.review(target)
            self.assertEqual(partial["status"], "NEEDS_EVIDENCE")
            self.assertEqual(partial["incumbent"], "double-wall")
            self.assertTrue(any(decision["relation"] == "UNMEASURED" for decision in partial["rounds"][1]["decisions"]))
