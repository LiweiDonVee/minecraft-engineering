"""Bind engine results to actual GameTest observations and build a differential report."""

import hashlib
import json
import xml.etree.ElementTree as ET
from pathlib import Path

import model
import protocol


SERVER_SHA1 = "84194a2f286ef7c14ed7ce0090dba59902951553"
SERVER_VERSION_METADATA = (
    "https://piston-meta.mojang.com/v1/packages/"
    "b5489b3b37d583dd6d6e6c4b8db4e02784b01efb/1.20.1.json"
)
EXPECTED_MODS = {
    "minecraft": "1.20.1",
    "fabricloader": "0.16.10",
    "fabric-gametest-api-v1": "1.2.13+1802ada577",
    "fabric-resource-loader-v0": "0.11.10+1802ada577",
    "fabric-api-base": "0.4.31+1802ada577",
    "mce_test_fixture": "0.1.0",
    "mixinextras": "0.4.1",
    "java": "17",
}


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def assess(directory):
    fixture_path = directory / "fixture.json"
    trace_path = directory / "game.jsonl"
    xml_path = directory / "gametest.xml"
    fixture = load_json(fixture_path)
    rows = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
    header = next(row for row in rows if row["type"] == "header")
    initial = next(row for row in rows if row["type"] == "initialization")
    samples = [row for row in rows if row["type"] == "sample"]
    checks = {
        "fixture_identity": header["fixtureSha256"] == sha256(fixture_path)
                            and header["design"] == fixture["name"],
        "profile_matches": header["game"] == "1.20.1" and header["mods"] == EXPECTED_MODS,
        "clean_containers": set(initial["tokens"]) == set(fixture["containers"])
                            and all(value == 0 for value in initial["tokens"].values()),
        "collectors_locked": all(initial["probes"][f"unlock_{side}"] == "false" for side in "ab"),
        "shared_chest": initial["probes"]["x_bank_left"] == "LEFT"
                        and initial["probes"]["x_bank_right"] == "RIGHT",
    }
    native_tests = ET.parse(xml_path).findall(".//testcase")
    checks["native_gametest"] = len(native_tests) == 1 and not any(
        case.find("failure") is not None or case.find("error") is not None
        or case.find("skipped") is not None for case in native_tests
    )
    violations = protocol.check_contract(fixture, samples)
    predictions = model.simulate(fixture)
    differences = model.compare(predictions, samples)
    checks["contract"] = not violations
    checks["exact_differential"] = (differences["lengths_match"]
                                    and not any(differences["differences"].values()))
    model_path = directory / "model.jsonl"
    with model_path.open("w", encoding="utf-8") as stream:
        stream.writelines(json.dumps(row) + "\n" for row in predictions)
    if fixture["name"] == "manual":
        before = {**load_json(model.RULE_PATH), "id": "mce.arbiter.java.1.20.1.v1",
                  "return_hopper_delay": 0}
        write_json(directory / "calibration.json", {
            "scope": "Manual fixture used for calibration before the holdout",
            "prior_rule": before,
            "before": model.compare(model.simulate(fixture, before), samples),
            "frozen_return_hopper_delay_ticks": 7,
        })
    profile = {
        "edition": "Java",
        "game": header["game"],
        "mojang_server_sha1": SERVER_SHA1,
        "mojang_version_metadata": SERVER_VERSION_METADATA,
        "mods": header["mods"],
        "java_runtime": header["java"],
        "test_world": header["world"],
        "observation_phase": header["phase"],
    }
    report = {
        "status": "PASS" if all(checks.values()) else "FAIL",
        "design": fixture["name"],
        "profile": profile,
        "profile_sha256": hashlib.sha256(json.dumps(profile, sort_keys=True).encode("utf-8")).hexdigest(),
        "checks": checks,
        "block_placements": sum(block["block"] != "minecraft:air" for block in fixture["blocks"]),
        "contract": {
            "scenarios": [name for name, *_ in protocol.CASES],
            "deadline_gt": protocol.DEADLINE,
            "violations": violations,
            "continuous_samples": len(samples),
        },
        "difference_counts": {channel: len(rows) for channel, rows in differences["differences"].items()},
        "differential": differences,
        "output_transitions": model.changes((row["tick"], protocol.output(row)) for row in samples),
        "held_history_witnesses": [
            {"tick": row["tick"], "inputs": row["inputs"], "output": protocol.output(row)}
            for row in samples if row["tick"] in (protocol.PERIOD + 110, 2 * protocol.PERIOD + 110)
        ],
        "sha256": {path.name: sha256(path) for path in (fixture_path, trace_path, xml_path, model_path,
                                                       model.RULE_PATH)},
    }
    write_json(directory / "report.json", report)
    return report
