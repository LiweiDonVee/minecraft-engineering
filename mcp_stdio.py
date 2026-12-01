"""Optional stdio MCP adapter for engineering jobs and verified receiver patches."""

import hashlib
import json
import os
import shutil
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid4

from mcp.server.fastmcp import FastMCP
from pydantic import StrictInt

import evidence
import create_station
import furnace_feed
import mce
import production_line
import receiver_patch


server = FastMCP("Minecraft Engineering")
executor = ThreadPoolExecutor(max_workers=1)
jobs = {}
Case = Enum("Case", {name.replace("-", "_"): name for name in mce.CASES}, type=str)
_evidence_root = os.environ.get("MCE_EVIDENCE_ROOT")
ARCHIVED_EVIDENCE = Path(_evidence_root).resolve() if _evidence_root else None
RECORDED_FILES = (
    "fixture.json", "layout-result.json", "game.jsonl", "gametest.xml",
    "verification/fixture.json", "verification/game.jsonl", "verification/gametest.xml",
)
PATCH_MANIFEST_URI = "mce://jobs/{job_id}/patch/manifest"
PATCH_DATAPACK_URI = "mce://jobs/{job_id}/patch/datapack"
BUILD_MANIFEST_URI = "mce://jobs/{job_id}/build/manifest"
BUILD_BLUEPRINT_URI = "mce://jobs/{job_id}/build/litematic"


@dataclass(frozen=True)
class JobOutcome:
    summary: dict[str, Any]
    manifest: str | None = None
    datapack: bytes | None = None
    production_manifest: str | None = None
    production_blueprint: bytes | None = None


def submit(kind, case, operation):
    job_id = uuid4().hex
    base = Path(os.environ.get("MCE_JOB_ROOT", mce.ROOT / "runs" / "mcp"))
    target = (base / job_id).resolve()
    jobs[job_id] = (kind, case, target, executor.submit(operation, case, target))
    return {"job_id": job_id, "case": case, "operation": kind}


def solve_case(case, target, *, order=None):
    _, answer = mce.prepare(case, order)
    target.mkdir(parents=True)
    evidence.write_json(target / "layout-result.json", answer)
    return JobOutcome({"status": answer.get("status", "HAND_WIRED"), "layout": answer})


def assess_recorded(case, target):
    source = ARCHIVED_EVIDENCE / case
    target.mkdir(parents=True)
    for relative in RECORDED_FILES:
        if (source / relative).is_file():
            (target / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / relative, target / relative)
    try:
        fixture, plan = mce.prepare(case)
        if (evidence.load_json(target / "fixture.json") == fixture
                and evidence.load_json(target / "layout-result.json") == plan):
            return furnace_feed.assess(target)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    result = {"case": case, "status": "INCONCLUSIVE", "generated_hypothesis": {"status": "inconclusive"},
              "winner": None, "reason": "Recorded evidence is incomplete or does not match the registered case."}
    evidence.write_json(target / "report.json", result)
    return result


def recorded_application(generated, patch):
    """Return the exact historical ZIP only when its application evidence binds to this export."""
    source = ARCHIVED_EVIDENCE / "furnace-receiver-patch"
    try:
        if evidence.load_json(source / "patch.json") != patch:
            return None
        original = evidence.load_json(source / "fixture.json")
        requested = evidence.load_json(generated / "fixture.json")
        if any(original[key] != requested[key] for key in ("name", "phase", "request", "probes")):
            return None
        report = receiver_patch.assess(source, write_report=False)
        datapack = (source / receiver_patch.PACK).read_bytes()
        if report["status"] == "PASS" and hashlib.sha256(datapack).hexdigest() == original["application"]["datapack_sha256"]:
            return datapack, {"status": "VERIFIED", "source": "recorded_gametest", "trace_sha256": report["trace_sha256"],
                              "window_gt": report["window_gt"], "fuel": report["native_fuel"]}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def validate_case(case, target, *, order=None, solved_plan=None):
    domain = mce.CASES[case]
    if solved_plan is not None and mce.prepare(case, order)[1] != solved_plan:
        raise ValueError("The registered planner changed since the solve job")
    recorded = ARCHIVED_EVIDENCE is not None and domain is furnace_feed
    if recorded:
        report = assess_recorded(case, target)
    else:
        forge = os.environ.get("MCE_CREATE_FORGE_SERVER") if domain is create_station else None
        _, report = mce.replay(case, out=target, offline=os.environ.get("MCE_OFFLINE") == "1",
                               forge_server=Path(forge) if forge else None, order=order)
    summary = {**domain.summarize(report), "evidence_mode": "recorded" if recorded else "current"}
    if domain is production_line and report["status"] == "PASS":
        return JobOutcome(summary, production_manifest=(target / production_line.SIDECAR).read_text(encoding="utf-8"),
                          production_blueprint=(target / production_line.BLUEPRINT).read_bytes())
    if domain is not furnace_feed or not receiver_patch.exportable(report):
        return JobOutcome(summary)
    if not recorded:
        summary["patch_application"] = {"status": "INCONCLUSIVE", "reason": "No recorded application evidence was supplied."}
        return JobOutcome(summary)

    with TemporaryDirectory(dir=target, prefix="receiver-export-") as directory:
        generated = Path(directory)
        patch = receiver_patch.export(target, generated)
        historical = recorded_application(generated, patch)
    if historical is None:
        summary["patch_application"] = {"status": "INCONCLUSIVE", "reason": "Matching application evidence is unavailable."}
        return JobOutcome(summary)
    datapack, application = historical

    summary["patch_application"] = application
    manifest = {
        "patch": patch,
        "entrypoint": {"command_template": f"/execute positioned X Y Z run function {patch['function']}",
                       "anchor": "Integer layout origin, at the stone directly below the entry contact block."},
        "application_evidence": application,
        "datapack": {"filename": receiver_patch.PACK, "mime_type": "application/zip", "size_bytes": len(datapack),
                     "sha256": hashlib.sha256(datapack).hexdigest()},
    }
    return JobOutcome(summary, json.dumps(manifest, indent=2), datapack)


@server.tool()
def design_solve(case: Case = Case.holdout) -> dict[str, Any]:
    """Submit engineering analysis for a registered design case."""
    return submit("solve", case.value, solve_case)


@server.tool()
def design_validate(case: Case = Case.holdout) -> dict[str, Any]:
    """Run available validation and report the evidence for a registered case."""
    return submit("validate", case.value, validate_case)


@server.tool()
def production_solve(quantity: StrictInt, deadline_gt: StrictInt, max_furnaces: StrictInt) -> dict[str, Any]:
    """Plan a Java 1.20.1 smooth-stone order of 1–64 items with a deadline and up to four furnaces."""
    order = production_line.order_input({"quantity": quantity, "deadline_gt": deadline_gt, "max_furnaces": max_furnaces})
    return submit("solve", production_line.CASE, lambda case, target: solve_case(case, target, order=order))


@server.tool()
def production_validate(solve_job_id: str) -> dict[str, Any]:
    """Replay a completed production solve in an isolated game. Pass the solve job ID from this MCP session."""
    entry = jobs.get(solve_job_id)
    if entry is None or entry[:2] != ("solve", production_line.CASE) or not entry[3].done():
        raise ValueError("Expected a completed smooth-stone solve job from this session")
    plan = entry[3].result().summary["layout"]
    if plan["status"] != "FEASIBLE_MODEL":
        raise ValueError(f"Production solve has no layout to validate: {plan['status']}")
    return submit("validate", production_line.CASE,
                  lambda case, target: validate_case(case, target, order=plan["order"], solved_plan=plan))


@server.tool()
def job_get(job_id: str) -> dict[str, Any]:
    """Read job status, its result and available artifact resource URIs."""
    if job_id not in jobs:
        return {"job_id": job_id, "status": "NOT_FOUND"}
    operation, case, target, future = jobs[job_id]
    summary = {"job_id": job_id, "operation": operation, "case": case, "directory": str(target)}
    if not future.done():
        return {**summary, "status": "RUNNING" if future.running() else "QUEUED"}
    try:
        outcome = future.result()
        response = {**summary, "status": "COMPLETED", "result": outcome.summary}
        if outcome.datapack is not None:
            response["artifacts"] = {"receiver_patch": {
                "manifest_uri": PATCH_MANIFEST_URI.format(job_id=job_id),
                "datapack_uri": PATCH_DATAPACK_URI.format(job_id=job_id),
            }}
        if outcome.production_blueprint is not None:
            response["artifacts"] = {"production_build": {
                "manifest_uri": BUILD_MANIFEST_URI.format(job_id=job_id),
                "litematic_uri": BUILD_BLUEPRINT_URI.format(job_id=job_id),
            }}
        return response
    except Exception as error:
        return {**summary, "status": "FAILED", "error": str(error)}


@server.resource("mce://jobs/{job_id}/report", mime_type="application/json")
def job_report(job_id: str) -> str:
    """Read the immutable report for a successfully completed job in this session."""
    if job_id not in jobs:
        raise ValueError("Unknown job")
    operation, _, target, future = jobs[job_id]
    if not future.done():
        raise ValueError("Job is still running")
    future.result()
    file = "layout-result.json" if operation == "solve" else "report.json"
    return (target / file).read_text(encoding="utf-8")


def patch_outcome(job_id):
    entry = jobs.get(job_id)
    if entry is not None:
        operation, _, _, future = entry
        if operation == "validate" and future.done() and future.exception() is None:
            outcome = future.result()
            if outcome.datapack is not None:
                return outcome
    raise ValueError("No receiver patch is available for this job")


@server.resource(PATCH_MANIFEST_URI, mime_type="application/json")
def job_patch_manifest(job_id: str) -> str:
    """Read the patch, preconditions, entrypoint and evidence for a confirmed receiver repair."""
    return patch_outcome(job_id).manifest


@server.resource(PATCH_DATAPACK_URI, mime_type="application/zip")
def job_patch_datapack(job_id: str) -> bytes:
    """Download the Java 1.20.1 data pack for this job's confirmed receiver repair."""
    return patch_outcome(job_id).datapack


def production_outcome(job_id):
    entry = jobs.get(job_id)
    if entry is not None and entry[:2] == ("validate", production_line.CASE):
        future = entry[3]
        if future.done() and future.exception() is None:
            outcome = future.result()
            if outcome.production_blueprint is not None:
                return outcome
    raise ValueError("No verified production build is available for this job")


@server.resource(BUILD_MANIFEST_URI, mime_type="application/json")
def job_build_manifest(job_id: str) -> str:
    """Read the inputs, output, materials and evidence binding for a verified production build."""
    return production_outcome(job_id).production_manifest


@server.resource(BUILD_BLUEPRINT_URI, mime_type="application/octet-stream")
def job_build_litematic(job_id: str) -> bytes:
    """Download the verified Java 1.20.1 production structure as a Litematica projection."""
    return production_outcome(job_id).production_blueprint


if __name__ == "__main__":
    server.run(transport="stdio")
