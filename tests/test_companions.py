import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import companions
import evidence
import litematic


ROOT = Path(__file__).resolve().parents[1]
DESIGN = ROOT / "evidence/production-iteration"
NATIVE = ROOT / "evidence/companions"


class CompanionKit(unittest.TestCase):
    def test_bundle_uses_one_origin_and_pinned_mod_downloads(self):
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder)
            plan = companions.bundle(destination, DESIGN, [-32, 80, -48], 4200)
            self.assertEqual(plan["size"], [2, 7, 3])
            self.assertEqual(plan["output_blocks"], [[-32, 80, -47], [-31, 80, -47]])
            self.assertEqual(plan["waypoints"][0]["command"], "/fctp -31.0 89.0 -52.5")
            with ZipFile(destination / companions.PACK) as archive:
                self.assertEqual(archive.read(f"client-overrides/schematics/{companions.SCHEMATIC}"),
                                 (DESIGN / "incumbent.litematic").read_bytes())
                self.assertEqual(archive.read("overrides/mce/inspection.json"), companions.encoded(plan))
                self.assertEqual(archive.read(f"overrides/mce/{companions.MONITOR}"), (destination / companions.MONITOR).read_bytes())
                self.assertFalse(any(name.endswith(".jar") for name in archive.namelist()))
                pins = companions.profile_for("tweakeroo")
                mod_entries = json.loads(archive.read("modrinth.index.json"))["files"]
                self.assertEqual(len(mod_entries), len(pins["mods"]))
                for entry, mod in zip(mod_entries, pins["mods"]):
                    self.assertEqual(entry["hashes"], mod["hashes"])
                    self.assertEqual(entry["downloads"], [mod["download"]])
                self.assertEqual([entry["path"] for entry in mod_entries if entry["env"]["server"] == "required"],
                                 [f"mods/{mod['file']}" for mod in pins["mods"] if mod["id"] == "carpet"])
            with ZipFile(destination / companions.MONITOR) as archive:
                start = archive.read("data/mce_monitor/functions/start.mcfunction").decode("ascii")
                self.assertIn("set from block -32 80 -47 Items", start)
                self.assertIn("set from block -31 80 -47 Items", start)

    def test_freecam_pack_uses_the_same_measurement_and_its_own_camera(self):
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder)
            plan = companions.bundle(destination, DESIGN, [96, 80, 96], 4200, camera="freecam")
            self.assertEqual(plan, evidence.load_json(NATIVE / "inspection.json"))
            with ZipFile(destination / companions.PACKS["freecam"]) as archive:
                index = json.loads(archive.read("modrinth.index.json"))
                filenames = {entry["path"] for entry in index["files"]}
                self.assertIn("mods/freecam-fabric-1.2.1+1.20.jar", filenames)
                self.assertFalse(any("tweakeroo" in name or "tweakermore" in name for name in filenames))
                self.assertNotIn("client-overrides/config/tweakermore.json", archive.namelist())
                self.assertIn(b"97.0, 89.0, 91.5", archive.read("overrides/mce/巡检指南.md"))

    def test_rejects_a_schematic_with_changed_block_state(self):
        _, build, product, trace = companions.verified_layout(DESIGN)
        blocks = [dict(block) for block in build["blocks"]]
        lever = next(block for block in blocks if block["block"] == "minecraft:lever")
        lever["states"] = {**lever["states"], "powered": "false" if lever["states"]["powered"] == "true" else "true"}
        with tempfile.TemporaryDirectory() as folder:
            malformed = Path(folder) / "changed.litematic"
            litematic.export(malformed, "changed", blocks)
            with patch.object(companions, "verified_layout", return_value=(malformed, build, product, trace)):
                with self.assertRaisesRegex(ValueError, "verified coordinates or block states"):
                    companions.project_build(DESIGN, [96, 80, 96], 4200)

    def test_archived_carpet_stock_recomputes_and_binds_to_the_kit(self):
        plan = evidence.load_json(NATIVE / "inspection.json")
        _, generated = companions.project_build(DESIGN, plan["origin"], plan["warp_ticks"])
        self.assertEqual(plan, generated)
        storage = NATIVE / companions.MONITOR_STORAGE
        measurement = companions.measure(plan, storage)
        receipt = evidence.load_json(NATIVE / "carpet-observed.json")
        self.assertEqual({key: value for key, value in measurement.items() if key != "status"},
                         {key: receipt[key] for key in measurement if key != "status"})
        self.assertEqual([row["delta"] for row in measurement["outlets"]], [0, 37])
        self.assertEqual(measurement["elapsed_ticks"], 4200)
        with self.assertRaisesRegex(ValueError, "another kit"):
            companions.measure({**plan, "warp_ticks": 4201}, storage)

        for file in ("client-observed.json", "freecam-observed.json"):
            client = evidence.load_json(NATIVE / file)
            self.assertEqual(client["status"], "PASS")
            self.assertEqual(client["source_sha256"], plan["source_sha256"])
            self.assertEqual(client["projection"]["origin"], plan["origin"])
            self.assertEqual([row["camera_after"] for row in client["camera"]["waypoints"]],
                             [row["camera"] for row in plan["waypoints"]])
            self.assertEqual(client["camera"]["player_before"], client["camera"]["player_after"])
            self.assertEqual(client["minihud"]["displayed_coordinates"], "x: 96.5 y: 84.5 z: 93.5")
