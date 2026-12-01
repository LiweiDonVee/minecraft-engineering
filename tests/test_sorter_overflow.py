import json
import shutil
import tempfile
import unittest
from pathlib import Path

import filter_synthesis
import mce


ROOT = Path(__file__).resolve().parents[1]


class SorterSynthesis(unittest.TestCase):
    def test_nominal_behavior_does_not_prove_overflow_isolation(self):
        _, plan = mce.prepare(filter_synthesis.CASE)
        controls = plan["controls"]
        short = controls["shorter"]
        self.assertEqual(short["status"], "UNSAT")
        self.assertTrue(all(row["isolated"] == 0 for row in short["by_wire_length"].values()))
        self.assertEqual(short["nominal_only"]["endpoints"], {"rest": [0, 0], "one": [1, 0], "full": [2, 1]})
        self.assertEqual(plan["selected"]["wire"], 4)
        self.assertEqual(plan["selected"]["target_preload"], 15)
        self.assertEqual(controls["replacement_stock"]["selected"]["wire"], 3)

    def test_other_stock_changes_the_solution(self):
        order = {"target": "minecraft:snowball", "filler_stock": {"minecraft:string": 4}, "max_wire": 3}
        _, plan = mce.prepare(filter_synthesis.CASE, order)
        self.assertEqual(plan["status"], "FEASIBLE_MODEL")
        self.assertEqual(plan["selected"]["target_preload"], 10)
        self.assertEqual(plan["selected"]["fillers"], ["minecraft:string"] * 4)

    def test_archived_game_observations_match_synthesis_and_counterexample(self):
        with tempfile.TemporaryDirectory() as directory:
            source = ROOT / "evidence" / filter_synthesis.CASE
            target = Path(directory) / filter_synthesis.CASE
            shutil.copytree(source, target)
            observed = filter_synthesis.assess(target)
            self.assertEqual(observed, json.loads((source / "report.json").read_bytes()))
            self.assertEqual(observed["status"], "PASS")
            self.assertEqual(observed["requested_probe"], "selected")
            receipts = {name: arm["filters"]["full"]["witnessOut"][1] for name, arm in observed["trials"].items()}
            self.assertEqual(receipts, {"reference": 0, "requested": 0, "shorter": 1, "replacement_stock": 0})
