"""Build, import and measure four-block item elevators in the existing GameTest runner."""

import csv
import hashlib
import json
import math
import os
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from html.parser import HTMLParser
from itertools import combinations
from pathlib import Path
from urllib.parse import urlsplit

import arbiter_case
import evidence
import litematic


ROOT = Path(__file__).resolve().parent
CASES = ("item-lift",)
LOAD = 128
HEIGHT = 4
DEADLINE = 1200
SAMPLE_TICKS = 1280
PHASES = (0, 3)
STEADY_BUDGET = 600
LIVE_FIELDS = {"powered": "false", "triggered": "false", "enabled": "true",
               "power": "0", "extended": "false"}
CONTAINERS = {"minecraft:chest", "minecraft:barrel", "minecraft:dropper",
              "minecraft:dispenser", "minecraft:hopper", "minecraft:furnace"}


class MediaFireLink(HTMLParser):
    url = None

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "a" and values.get("id") == "downloadButton":
            self.url = values.get("href")


def http_read(url, limit):
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 MCE-Lift-Benchmark"})
    with urllib.request.urlopen(request, timeout=20) as response:
        body = response.read(limit + 1)
    if len(body) > limit:
        raise ValueError(f"Unexpected response size from {url}")
    return body


def get_source(source):
    root = Path(os.environ.get("MCE_LIFT_SOURCES", ROOT / "runs" / "lift-sources"))
    path = root / source["file"]
    if not path.is_file():
        try:
            url = source["download"]
            if urlsplit(url).hostname == "www.mediafire.com":
                page = MediaFireLink()
                page.feed(http_read(url, 1024 * 1024).decode("utf-8", errors="replace"))
                host = urlsplit(page.url or "")
                if host.scheme != "https" or not (host.hostname or "").endswith(".mediafire.com"):
                    raise ValueError("MediaFire file link was unavailable")
                url = page.url
            content = http_read(url, 64 * 1024)
        except (OSError, ValueError) as error:
            raise RuntimeError(f"Download {source['page']} to {path}: {error}") from error
        if hashlib.sha256(content).hexdigest() != source["sha256"]:
            raise ValueError(f"Official download hash changed: {source['id']}")
        root.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    if evidence.sha256(path) != source["sha256"]:
        raise ValueError(f"Source hash mismatch: {path}")
    return litematic.load(path)


def block(x, y, z, name, **states):
    return {"pos": [x, y, z], "block": f"minecraft:{name}", "states": states}


def specimen(name, blocks, inlet, outlet, *, start=(), source=None, candidate=None):
    blocks = sorted(blocks, key=lambda item: (
        item["block"] not in {"minecraft:smooth_stone", "minecraft:iron_block", "minecraft:stone"},
        item["pos"][1], item["pos"][2], item["pos"][0]))
    if len({tuple(item["pos"]) for item in blocks}) != len(blocks):
        raise ValueError(f"Duplicate specimen coordinates: {name}")
    if {pos[1] - src[1] for src in inlet for pos in outlet} != {HEIGHT}:
        raise ValueError(f"Wrong inlet to outlet rise: {name}")
    return {"id": name, "blocks": blocks, "inlet": inlet, "outlet": outlet, "startupLast": start,
            "source": source, "candidate": candidate}


def imports(source_records):
    for source in source_records:
        doc = get_source(source)
        name = source["id"]
        if name == "storage-c1-plus2":
            region = doc["Regions"]["C1"]
        else:
            region, = doc["Regions"].values()
        if any(entity.get("Items") for entity in region.get("TileEntities", [])):
            raise ValueError(f"Unexpected nonempty containers in public source: {name}")
        blocks = litematic.unpack_region(region)
        for state in (item["states"] for item in blocks):
            for key in LIVE_FIELDS.keys() & state.keys():
                state[key] = LIVE_FIELDS[key]
        origin = {**source, "region": "C1" if name == "storage-c1-plus2" else next(iter(doc["Regions"])),
                  "litematica_version": doc["Version"], "source_data_version": doc["MinecraftDataVersion"],
                  "author_in_file": doc["Metadata"].get("Author")}
        if name == "reddit-double":
            blocks = [{**item, "pos": item["pos"][:2] + [0]} for item in blocks if item["pos"][2] == 3]
            yield specimen(name, blocks, [[4, 5, 0], [5, 5, 0]], [[2, 9, 0], [3, 9, 0]], source=origin)
        elif name == "storage-c1-plus2":
            top = [item for item in blocks if item["pos"][1] == 3]
            for y in (4, 5):
                blocks.extend({**item, "pos": [item["pos"][0], y, item["pos"][2]]} for item in top)
            blocks.extend((block(0, 2, 0, "chest"), block(1, 6, 0, "chest")))
            yield specimen(name, blocks, [[0, 2, 0]], [[1, 6, 0]], source=origin)
        else:
            blocks.extend((block(0, 1, 0, "chest"), block(1, 5, 0, "chest")))
            yield specimen(name, blocks, [[0, 1, 0]], [[1, 5, 0]], start=[[2, 1, 0]], source=origin)


def synthesize(height):
    stages = tuple(range(height + 1))
    feasible = []
    for count in range(1, len(stages) + 1):
        for clocks in combinations(stages, count):
            coverage = {stage for drive in clocks for stage in (drive, drive - 1) if stage >= 0}
            if coverage == set(stages):
                feasible.append({"layers": clocks, "bottom_direct": 0 in clocks,
                                 "observer_count": 2 * len(clocks)})
    chosen = min(feasible, key=lambda row: (row["bottom_direct"], row["observer_count"], row["layers"]))
    return {"status": "CANDIDATES", "rise": height, "clock_layouts_considered": 1 << len(stages),
            "coverage_feasible": feasible, "chosen_sparse_clock": chosen["layers"],
            "model": "An observer clock may directly drive its level and quasi-power the level below. "
                     "Avoid a direct pulse into the bottom dropper before minimizing observer count.",
            "startup_order": "Close the observer pairs from top to bottom in one game tick.",
            "consumers": ["single input hopper", "two inlet hoppers via a side transfer dropper"]}


def generated(design):
    sparse = design["chosen_sparse_clock"]
    for name, mask, lanes in (("mce-dense", range(HEIGHT + 1), 1), ("mce-sparse", sparse, 1),
                              ("mce-dual", sparse, 2)):
        blocks = [block(1, y, 0, "dropper", facing="up") for y in range(HEIGHT + 1)]
        blocks.extend((block(0, 0, 0, "hopper", facing="east"), block(1, HEIGHT + 1, 0, "chest")))
        startup = []
        for y in mask:
            blocks.extend((block(2, y, 0, "observer", facing="east"),
                           block(3, y, 0, "observer", facing="west")))
            startup.append([3, y, 0])
        inlet = [[0, 1, 0]]
        if lanes == 1:
            blocks.append(block(0, 1, 0, "chest"))
        else:
            blocks.extend((block(0, 1, 0, "chest", facing="east", type="left"),
                           block(0, 1, 1, "chest", facing="east", type="right"),
                           block(0, 0, 1, "hopper", facing="east"),
                           block(1, 0, 1, "dropper", facing="north"),
                           block(2, 0, 1, "observer", facing="east"),
                           block(3, 0, 1, "observer", facing="west")))
            inlet.append([0, 1, 1])
            startup.append([3, 0, 1])
        startup.sort(key=lambda pos: (-pos[1], -pos[2]))
        yield specimen(name, blocks, inlet, [[1, HEIGHT + 1, 0]], start=startup,
                       candidate={"clock_layers": list(mask), "feed_hoppers": lanes,
                                  "feed_ceiling_items_per_second": lanes * 2.5})


def prepare(case):
    design = synthesize(HEIGHT)
    own = list(generated(design))
    public = list(imports(evidence.load_json(ROOT / "lift-sources.json")))
    return {"name": case, "kind": "item_lift", "items": LOAD, "item": "minecraft:cobblestone",
            "phaseOffsets": PHASES, "ticks": SAMPLE_TICKS,
            "specimens": public + own}, design


def validate(directory, *, gradle, offline):
    arbiter_case.run_game_test(directory, gradle=gradle, offline=offline)
    return assess(directory)


def trial_metrics(fixture, samples, init, residue):
    issues = []
    n = fixture["items"]
    if not init["portsPresent"] or init["contents"] != 0:
        issues.append("ports_not_ready_or_nonempty")
    if len(samples) != fixture["ticks"] + 1:
        issues.append("wrong_number_of_samples")
    if (not samples or samples[0]["in"] != n or samples[0]["out"] != 0
            or any(row["tick"] != index for index, row in enumerate(samples))):
        issues.append("invalid_injection_or_sample_index")
    if any(after["worldTick"] != before["worldTick"] + 1 for before, after in zip(samples, samples[1:])):
        issues.append("nonconsecutive_game_ticks")
    if any(row["contained"] < 0 or row["contained"] + row["airborne"] != n for row in samples):
        issues.append("inventory_conservation")
    if any(after["out"] < before["out"] for before, after in zip(samples, samples[1:])):
        issues.append("output_not_monotone")
    first = next((row["tick"] for row in samples if row["out"] > 0), None)
    complete = next((row["tick"] for row in samples if row["out"] == n), None)
    at_deadline = samples[min(DEADLINE, len(samples) - 1)]["out"]
    at_window = samples[min(STEADY_BUDGET, len(samples) - 1)]["out"]
    if at_deadline != n:
        issues.append("incomplete_at_deadline")
    low = next((row for row in samples if row["out"] >= math.ceil(0.1 * n)), None)
    high = next((row for row in samples if row["out"] >= math.ceil(0.9 * n)), None)
    rate = None
    if low and high and high["tick"] > low["tick"]:
        rate = round((high["out"] - low["out"]) * 20 / (high["tick"] - low["tick"]), 4)
    idle = None
    if complete is not None and complete <= DEADLINE:
        tail = samples[DEADLINE:DEADLINE + 81]
        idle = sum(a != b for before, after in zip(tail, tail[1:])
                   for a, b in zip(before["observers"], after["observers"]))
    return {"status": "PASS" if not issues else "FAIL", "issues": issues, "samples": len(samples),
            "initial_world_tick": samples[0]["worldTick"], "first_item_gt": first,
            "complete_gt": complete, "delivered_at_600_gt": at_window, "delivered_at_deadline": at_deadline,
            "steady_items_per_second": rate, "observer_toggles_in_idle_80_gt": idle,
            "peak_airborne": max(row["airborne"] for row in samples), "residues": residue["residues"]}


def compare_runs(fixture, trace):
    rows = defaultdict(list)
    metadata = defaultdict(dict)
    for row in trace:
        trial = row.get("trial")
        if row["type"] == "sample":
            rows[trial].append(row)
        elif trial:
            metadata[trial][row["type"]] = row
    expected_trials = {f"{case['id']}@{phase}" for case in fixture["specimens"]
                       for phase in fixture["phaseOffsets"]}
    if set(rows) != expected_trials or set(metadata) != expected_trials:
        raise ValueError("GameTest trace does not contain the expected isolated trials")
    all_results = []
    for specimen in fixture["specimens"]:
        measured = []
        for phase in fixture["phaseOffsets"]:
            trial = f"{specimen['id']}@{phase}"
            info = metadata[trial]
            result = trial_metrics(fixture, rows[trial], info["initialization"], info["final"])
            measured.append({"phase_offset": phase, "origin": info["trial"]["origin"], **result})
        phase_origin = measured[0]["initial_world_tick"] - measured[0]["phase_offset"]
        if any(value["initial_world_tick"] - value["phase_offset"] != phase_origin for value in measured):
            raise ValueError("Trial phase offsets differ from the declared offsets")
        bounds = [max(item["pos"][axis] for item in specimen["blocks"])
                  - min(item["pos"][axis] for item in specimen["blocks"]) + 1 for axis in range(3)]
        all_results.append({
            "id": specimen["id"], "source": specimen["source"], "candidate": specimen["candidate"],
            "blocks": len(specimen["blocks"]), "bounds_xyz": bounds,
            "materials": dict(Counter(item["block"] for item in specimen["blocks"])),
            "inlet": specimen["inlet"], "outlet": specimen["outlet"],
            "status": "PASS" if all(row["status"] == "PASS" for row in measured) else "FAIL",
            "trials": measured,
        })
    return all_results, rows


def assess(directory):
    fixture_path = directory / "fixture.json"
    game_path = directory / "game.jsonl"
    fixture = evidence.load_json(fixture_path)
    with game_path.open(encoding="utf-8") as file:
        trace = [json.loads(line) for line in file]
    header = trace[0]
    native_tests = ET.parse(directory / "gametest.xml").findall(".//testcase")
    checks = {
        "fixture": header["fixtureSha256"] == evidence.sha256(fixture_path) and header["design"] == fixture["name"],
        "runtime": header["game"] == "1.20.1" and header["mods"] == evidence.EXPECTED_MODS,
        "native_gametest": len(native_tests) == 1 and not any(case.find(tag) is not None
                for case in native_tests for tag in ("failure", "error", "skipped")),
    }
    results, raw = compare_runs(fixture, trace)
    eligible = [row for row in results if row["candidate"] and row["status"] == "PASS"]
    winner = min(eligible, key=lambda row: (-min(trial["delivered_at_600_gt"] for trial in row["trials"]),
                    row["blocks"], max(trial["complete_gt"] for trial in row["trials"])), default=None)
    checks["two_working_community_references"] = sum(bool(row["source"]) and row["status"] == "PASS"
                                                       for row in results) >= 2
    checks["selected_tested_candidate"] = winner is not None
    profile = {"game": header["game"], "mods": header["mods"], "world": header["world"],
               "java": header["java"], "server_sha1": evidence.SERVER_SHA1, "sampling": header["phase"]}
    report = {
        "status": "PASS" if all(checks.values()) else "FAIL", "case": fixture["name"],
        "profile": profile,
        "profile_sha256": hashlib.sha256(json.dumps(profile, sort_keys=True).encode("utf-8")).hexdigest(),
        "protocol": {"height_blocks": HEIGHT, "batch": fixture["items"], "item": fixture["item"],
                     "deadline_gt": DEADLINE, "phase_offsets_gt": fixture["phaseOffsets"],
                     "comparison_window_gt": STEADY_BUDGET, "nominal_tps": 20},
        "checks": checks, "results": results,
        "winner": winner["id"] if winner else None,
        "ranking": "Within MCE candidates that pass both trials, maximize worst-phase delivery at 600 gt, "
                   "then minimize blocks, then minimize worst completion time.",
        "fixture_sha256": evidence.sha256(fixture_path), "raw_trace_sha256": evidence.sha256(game_path),
    }
    evidence.write_json(directory / "report.json", report)
    with (directory / "trace.csv").open("w", newline="", encoding="utf-8") as file:
        fields = ("trial", "tick", "worldTick", "in", "out", "contained", "airborne", "observers")
        output = csv.writer(file)
        output.writerow(fields)
        for samples in raw.values():
            output.writerows([row[key] for key in fields] for row in samples)
    if winner is not None:
        selected = next(spec for spec in fixture["specimens"] if spec["id"] == winner["id"])
        litematic.export(directory / "winner.litematic", selected["id"], selected["blocks"])
        last = {tuple(pos) for pos in selected["startupLast"]}
        base = [block for block in selected["blocks"] if tuple(block["pos"]) not in last]
        litematic.export(directory / "winner-before-start.litematic", selected["id"] + "-before-start", base)
        starts = [line["commands"] for line in trace if line["type"] == "startup"
                  and line["trial"].split("@")[0] == winner["id"]]
        if starts:
            if len(starts) != len(fixture["phaseOffsets"]) or any(commands != starts[0] for commands in starts):
                raise ValueError("Measured startup commands differed by trial")
            datapack = directory / "mce-lift-start"
            function = datapack / "data" / "mce_lift" / "functions" / "start.mcfunction"
            function.parent.mkdir(parents=True, exist_ok=True)
            function.write_text("\n".join(starts[0]) + "\n", encoding="utf-8")
            evidence.write_json(datapack / "pack.mcmeta", {
                "pack": {"pack_format": 15, "description": "Start the MCE lift clock bank"}
            })
        evidence.write_json(directory / "winner-ports.json", {
            key: selected[key] for key in ("id", "candidate", "inlet", "outlet", "startupLast")
        })
    return report


def summarize(report):
    return {"status": report["status"], "profile_sha256": report["profile_sha256"],
            "winner": report["winner"], "trial_count": sum(len(x["trials"]) for x in report["results"])}


def describe(report, directory=None):
    summary = summarize(report)
    suffix = f" {directory}" if directory is not None else ""
    return (f"{summary['status']} {summary['trial_count']} game trials, "
            f"MCE candidate={summary['winner']}.{suffix}")
