"""Export and replay a verified single-hopper repair as a Java 1.20.1 data pack."""

import itertools
import json
from zipfile import BadZipFile, ZipFile

import arbiter_case
import evidence
import furnace_feed


PHASE = "patch-application"
PACK = "mce-furnace-receiver-patch.zip"
FUNCTION = "mce_furnace_patch:apply"
FUNCTION_PATH = "data/mce_furnace_patch/functions/apply.mcfunction"
SCAN = {"min": [-2, -1, -1], "max": [7, 2, 5]}
PACK_META = {"pack": {"pack_format": 15, "description": "MCE single receiver repair for Java 1.20.1"}}


def hopper_state(port, enabled):
    return {"block": "minecraft:hopper", "states": {"enabled": str(enabled).lower(), "facing": port["facing"]}}


def block_expression(state):
    properties = ",".join(f"{key}={value}" for key, value in sorted(state["states"].items()))
    return f"{state['block']}[{properties}]"


def relative(position):
    return " ".join(f"~{value}" if value else "~" for value in position)


def function_text(patch):
    edit = patch["edit"]
    target = relative(edit["pos"])
    furnace = relative(patch["receiving_furnace"]["pos"])
    return (
        f"execute if dimension {patch['dimension']} if loaded {target} if loaded {furnace} "
        f"if block {target} {block_expression(edit['before'])} "
        f"if block {furnace} {patch['receiving_furnace']['block']} "
        f"unless data block {target} Items[0] unless data block {target} LootTable "
        f"run setblock {target} {block_expression(edit['after'])} replace\n"
    )


def exportable(report):
    return report["status"] == "PASS" and report.get("receiver_control_verification", {}).get("status") == "CONFIRMED"


def export(source, output):
    report = furnace_feed.assess(source, write_report=False)
    if not exportable(report):
        raise ValueError("A confirmed receiver repair is required to export this patch.")
    winner = next(item for item in report["native_candidate_comparison"] if item["id"] == report["winner"])
    (row, direction), = winner["receiverFacing"].items()
    baseline = report["native_baseline"]
    original = baseline["steps"]["as-built"]
    before, after = original["receiver_ports"][row], winner["receiver_ports"][row]
    if (after["facing"] != direction or before["hopper"] != after["hopper"]
            or not original["enabled_at_deadline"][row] or not winner["enabled_at_deadline"][row]):
        raise ValueError("The verified receiver must be enabled at a single fixed location.")
    patch = {
        "profile": report["request"]["profile"], "dimension": baseline["header"]["dimension"],
        "coordinates": "relative to the integer layout origin", "function": FUNCTION,
        "source": {"case": report["case"], "winner": winner["id"],
                   "diagnosis_trace_sha256": baseline["trace_sha256"],
                   "verification_trace_sha256": report["verification_trace_sha256"]},
        "edit": {"row": row, "pos": before["hopper"],
                 "before": hopper_state(before, original["enabled_at_deadline"][row]),
                 "after": hopper_state(after, winner["enabled_at_deadline"][row])},
        "receiving_furnace": {"pos": after["furnace"], "block": after["furnaceBlock"]},
        "preconditions": {"entity_ticking_chunks": True, "empty_inventory": True, "no_loot_table": True},
    }
    evidence.write_json(output / "patch.json", patch)
    with ZipFile(output / PACK, "w") as pack:
        pack.writestr("pack.mcmeta", json.dumps(PACK_META) + "\n")
        pack.writestr(FUNCTION_PATH, function_text(patch))

    initial = evidence.load_json(source / "fixture.json")
    probe = next(probe for probe in initial["probes"] if probe["id"] == "as-built")
    fixture = furnace_feed.make_fixture(initial["name"], initial["request"], PHASE, [probe])
    fixture["application"] = {"function": FUNCTION, "target": before["hopper"], "bounds": SCAN,
                              "datapack": PACK, "datapack_sha256": evidence.sha256(output / PACK),
                              "patch_sha256": evidence.sha256(output / "patch.json")}
    evidence.write_json(output / "fixture.json", fixture)
    return patch


def verify(directory, *, gradle, offline):
    arbiter_case.run_game_test(directory, gradle=gradle, offline=offline, datapack=directory / PACK)
    return assess(directory)


def pack_matches(directory, application, patch):
    try:
        path = directory / PACK
        with ZipFile(path) as pack:
            return (application["datapack"] == PACK and application["datapack_sha256"] == evidence.sha256(path)
                    and sorted(pack.namelist()) == sorted(["pack.mcmeta", FUNCTION_PATH])
                    and json.loads(pack.read("pack.mcmeta")) == PACK_META
                    and pack.read(FUNCTION_PATH).decode("utf-8") == function_text(patch))
    except (OSError, BadZipFile, ValueError):
        return False


def coord_key(position):
    return ",".join(map(str, position))


def assess(directory, *, write_report=True):
    fixture = evidence.load_json(directory / "fixture.json")
    patch = evidence.load_json(directory / "patch.json")
    application = fixture["application"]
    native = furnace_feed.read_game(directory, fixture)
    events = native.get("patch_applications", [])
    event = events[0] if len(events) == 1 else {}
    target = coord_key(patch["edit"]["pos"])
    axes = [range(low, high + 1) for low, high in zip(SCAN["min"], SCAN["max"])]
    footprint = {coord_key(pos) for pos in itertools.product(*axes)}
    before, after = event.get("before", {}), event.get("after", {})
    changed = sorted(key for key in before.keys() | after.keys() if before.get(key) != after.get(key))
    expected_probe = furnace_feed.formulate(fixture["name"], fixture["request"])[0]["probes"][0]
    result = native["steps"].get("as-built", {})
    anchor = event.get("anchor", [])
    world_pos = [a + offset for a, offset in zip(anchor, patch["edit"]["pos"])]
    command = f"execute positioned {' '.join(map(str, anchor))} run function {FUNCTION}"
    checks = {
        "same_original_layout": fixture["phase"] == PHASE and fixture["probes"] == [expected_probe],
        "patch_binding": application["patch_sha256"] == evidence.sha256(directory / "patch.json")
                         and application["target"] == patch["edit"]["pos"] and application["bounds"] == SCAN
                         and patch["profile"] == fixture["request"]["profile"]
                         and patch["dimension"] == native["header"].get("dimension"),
        "datapack_binding": pack_matches(directory, application, patch)
                            and f"file/{PACK}" in event.get("selectedPacks", []),
        "function_loaded": (event.get("functionLoaded") is True and event.get("function") == FUNCTION
                            and application["function"] == patch["function"] == FUNCTION),
        "position_resolved": len(anchor) == 3 and world_pos == event.get("target") and event.get("command") == command,
        "complete_scan": before.keys() == after.keys() == footprint,
        "single_cell": changed == [target],
        "native_states_match": (before.get(target) == block_expression(patch["edit"]["before"])
                                and after.get(target) == block_expression(patch["edit"]["after"])),
        "occupied_no_change": (event.get("afterOccupiedAttempt") == before and bool(event.get("markerBefore"))
                               and event.get("markerBefore") == event.get("markerAfter")),
        "repeat_no_change": (event.get("afterRepeat") == after and bool(event.get("targetDataAfter"))
                             and event.get("targetDataRepeated") == event.get("targetDataAfter")),
        "empty_before_application": event.get("emptyBefore") is True,
        "empty_hopper_data_preserved": (bool(event.get("targetDataBefore"))
                                       and event.get("targetDataBefore") == event.get("targetDataAfter")),
        "same_window_goal_met": bool(result and furnace_feed.meets(fixture["request"]["goal"], result["fuel"])),
    }
    report = {
        "status": "PASS" if all(checks.values()) and all(native["checks"].values()) else "FAIL",
        "source": patch["source"], "target": patch["edit"], "anchor": anchor, "world_target": world_pos,
        "checks": checks, "native_checks": native["checks"], "trace_sha256": native["trace_sha256"],
        "relation": {"scanned_cells": len(before), "changed_relative": changed,
                     "before": before.get(target), "after": after.get(target)},
        "window_gt": fixture["request"]["goal"]["window_gt"], "native_fuel": result.get("fuel"),
    }
    if write_report:
        evidence.write_json(directory / "report.json", report)
    return report
