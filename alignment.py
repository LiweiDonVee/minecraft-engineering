"""Find collision-face candidates for two hopper pickup zones and probe them in game."""

import json
import math
import xml.etree.ElementTree as ET
from pathlib import Path

import arbiter_case
import evidence


CASES = ("hopper-alignment",)
CONTROLS = ("stone", "chest", "ender_chest", "honey_block", "flower_pot")


def prepare(case):
    if case not in CASES:
        raise ValueError(f"Unknown alignment case {case}")
    probes = [{"block": "minecraft:" + block, "receiver": receiver, "under_surface": False}
              for block in CONTROLS for receiver in ("left", "right")]
    probes.extend({"block": "minecraft:" + block, "receiver": "left", "under_surface": True}
                  for block in ("chest", "ender_chest"))
    fixture = {"name": case, "kind": "hopper_alignment", "probes": probes,
               "observationTicks": 60, "itemWidth": 0.25, "boundaryX": 1.0,
               "bottomYAboveHoppers": 1.125, "pathZ": 0.5}
    return fixture, {
        "status": "CANDIDATES", "revision": "java-1.20.1",
        "query": "Find a contact face so the aligned item overlaps both adjacent hopper volumes.",
        "bounds": {"face_min_exclusive": fixture["boundaryX"] - fixture["itemWidth"],
                   "face_max_exclusive": fixture["boundaryX"]},
        "candidate_input": "Default block collision shapes, empty neighboring cells.",
        "probe_count": len(probes),
    }


def validate(directory, *, gradle, offline):
    arbiter_case.run_game_test(directory, gradle=gradle, offline=offline)
    return assess(directory)


def assess(directory):
    fixture_path = directory / "fixture.json"
    trace_path = directory / "game.jsonl"
    fixture = evidence.load_json(fixture_path)
    solved = evidence.load_json(directory / "layout-result.json")
    rows = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
    header = rows[0]
    catalog = next(row for row in rows if row["type"] == "catalog")
    complete = ET.parse(directory / "gametest.xml").findall(".//testcase")
    checks = {
        "fixture": header["fixtureSha256"] == evidence.sha256(fixture_path)
                   and (fixture, solved) == prepare(fixture["name"]),
        "dimensions": header["game"] == "1.20.1" and header["mods"] == evidence.EXPECTED_MODS
                      and math.isclose(catalog["itemWidth"], fixture["itemWidth"])
                      and catalog["hopperAbove"] == [0, 1, 0, 1, 2, 1]
                      and header["dimension"] == "minecraft:overworld",
        "native_gametest": len(complete) == 1 and not any(complete[0].find(flag) is not None
                           for flag in ("failure", "error", "skipped")),
    }
    expected = {(p["block"], p["receiver"], p["under_surface"]) for p in fixture["probes"]}
    observations = [row for row in rows if row["type"] == "probe"]
    keys = {(row["block"], row["receiver"], row["underSurface"]) for row in observations}
    checks["probe_coverage"] = keys == expected and len(observations) == len(expected)
    lo, hi = (solved["bounds"][key] for key in ("face_min_exclusive", "face_max_exclusive"))
    candidates = sorted(key for key, face in catalog["contactFaces"].items() if lo < face < hi)
    checks["known_controls"] = {"minecraft:chest", "minecraft:ender_chest"}.issubset(candidates) and not {
        "minecraft:stone", "minecraft:flower_pot"}.intersection(candidates)
    reports = []
    for row in observations:
        facing = catalog["contactFaces"][row["block"]]
        low = facing
        high = low + fixture["itemWidth"]
        left_overlap = low < 1 and high > 0
        right_overlap = low < 2 and high > 1
        left = left_overlap and not row["leftHasSourceInventory"] and row["receiver"] == "left"
        right = right_overlap and row["receiver"] == "right"
        target = (int(left), int(right))
        actual = (row["leftDelivered"], row["rightDelivered"])
        bounds_match = all(math.isclose(a, b, abs_tol=1e-6) for a, b in zip(row["itemXBounds"], (low, high)))
        measures_ok = (
            bounds_match and actual == target and row["loose"] + sum(actual) == 1
            and row["leftEnabled"] == (row["receiver"] == "left")
            and row["rightEnabled"] == (row["receiver"] == "right")
        )
        reports.append({**row, "shapeFaceX": facing, "bothGeometry": left_overlap and right_overlap,
                        "expectedDelivered": list(target), "pass": measures_ok})
    checks["geometry_and_delivery"] = all(row["pass"] for row in reports)
    checks["source_inventory_counterexample"] = any(
        row["block"] == "minecraft:chest" and row["underSurface"] and row["bothGeometry"]
        and row["leftHasSourceInventory"] and row["leftDelivered"] == 0 for row in reports) and any(
        row["block"] == "minecraft:ender_chest" and row["underSurface"] and row["leftDelivered"] == 1
        for row in reports)
    result = {"status": "PASS" if all(checks.values()) else "FAIL", "checks": checks, "rules": solved,
              "catalog_blocks": catalog["examined"], "catalog_with_contact_face": len(catalog["contactFaces"]),
              "shape_candidates": candidates, "probes": reports, "profile": header,
              "raw_trace_sha256": evidence.sha256(trace_path),
              "limits": "The given two-hopper objective and axis are fixed. Registry candidates are spatial leads. "
                        "The ready fixture probes isolate single-item pickup, without a full fuel distributor."}
    evidence.write_json(directory / "report.json", result)
    return result


def summarize(report):
    return {key: report[key] for key in ("status", "catalog_blocks", "shape_candidates", "probes")}


def describe(report, directory=None):
    suffix = f". {directory}" if directory else ""
    return f"{report['status']} {len(report['shape_candidates'])} shape candidates, {len(report['probes'])} game probes{suffix}"
