import gzip
import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import litematic
import production_line


ROOT = Path(__file__).resolve().parents[1]


class ProductionPlanning(unittest.TestCase):
    def test_order_changes_layout_and_can_prove_bounded_unsat(self):
        for limit, deadline, expected in ((4, 1700, 4), (4, 3000, 2), (2, 1700, None)):
            with self.subTest(limit=limit, deadline=deadline):
                order = {"quantity": 12, "deadline_gt": deadline, "max_furnaces": limit}
                fixture, plan = production_line.prepare(production_line.CASE, order)
                if expected is None:
                    self.assertEqual(plan["status"], "UNSAT")
                    self.assertNotIn("blocks", fixture)
                    self.assertTrue(all(not row["budget_ok"] or row["ideal_lower_bound_gt"] > deadline
                                        for row in plan["candidates"]))
                else:
                    self.assertEqual(plan["selected"]["furnaces"], expected)
                    self.assertEqual(len({tuple(block["pos"]) for block in fixture["blocks"]}), 13 * expected // 2)

    def test_prediction_gap_is_unknown(self):
        _, plan = production_line.prepare(production_line.CASE, {"quantity": 1, "deadline_gt": 410, "max_furnaces": 4})
        self.assertEqual(plan["status"], "UNKNOWN")


class ProductionEvidence(unittest.TestCase):
    def test_archived_game_readbacks_regenerate_the_exact_build(self):
        cases = (("tight", 12, 1427, 1988, 2, 0), ("economy", 12, 2627, 3188, 1, 0), ("holdout", 37, 4027, 4388, 2, 1))
        for case, quantity, normal, blocked, width, affected_lane in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as directory:
                source = ROOT / "evidence" / f"production-{case}"
                target = Path(directory) / case
                shutil.copytree(source, target)
                report = production_line.assess(target)
                self.assertEqual(report["status"], "PASS")
                self.assertEqual((report["trials"]["normal"]["last_gt"], report["trials"]["blocked"]["last_gt"]), (normal, blocked))
                self.assertEqual(report["trials"]["blocked"]["delivered"], quantity)
                self.assertEqual(report["trials"]["blocked"]["diagnosis"]["position"], [affected_lane, 3, 0])
                generated = (target / production_line.BLUEPRINT).read_bytes()
                archived = (source / production_line.BLUEPRINT).read_bytes()
                self.assertEqual(gzip.decompress(generated), gzip.decompress(archived))
                self.assertEqual(hashlib.sha256(generated).hexdigest(), report["build"]["sha256"])
                region, = litematic.load(target / production_line.BLUEPRINT)["Regions"].values()
                self.assertEqual(litematic.shape(region), (width, 7, 4))
                fixture = json.loads((target / "fixture.json").read_bytes())
                expected = [{"pos": [b["pos"][0], b["pos"][1], b["pos"][2] + 2], "block": b["block"], "states": b["states"]}
                            for b in fixture["blocks"]]
                self.assertCountEqual(litematic.unpack_region(region), expected)

    def test_inventory_creation_cannot_pass_audit(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "altered"
            shutil.copytree(ROOT / "evidence" / "production-tight", target)
            trace = target / "game.jsonl"
            rows = [json.loads(line) for line in trace.read_bytes().splitlines()]
            row = next(row for row in rows if row["type"] == "sample" and row["mode"] == "normal" and row["tick"] == 100)
            row["stock"]["middle0"][1] += 1
            trace.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
            report = production_line.assess(target)
            self.assertEqual(report["status"], "FAIL")
            self.assertFalse(report["checks"]["mass_balance:normal"])
            self.assertNotIn("build", report)


if __name__ == "__main__":
    unittest.main()
