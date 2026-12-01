"""Read and verify a receiver patch through a separate MCP stdio client."""

import argparse
import asyncio
import base64
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import McpError
from mcp.types import BlobResourceContents, TextResourceContents


ROOT = Path(__file__).resolve().parents[2]
CASE = "furnace-feed-c"
PATCH_RECORD = "furnace-receiver-patch"
MANIFEST_URI = "mce://jobs/{job_id}/patch/manifest"
DATAPACK_URI = "mce://jobs/{job_id}/patch/datapack"


async def complete(session, operation):
    reply = await session.call_tool(operation, {"case": CASE})
    assert not reply.isError, reply
    job_id = reply.structuredContent["job_id"]
    for _ in range(120):
        response = await session.call_tool("job_get", {"job_id": job_id})
        state = response.structuredContent
        if state["status"] not in ("QUEUED", "RUNNING"):
            assert state["status"] == "COMPLETED", state
            return state
        await asyncio.sleep(0.1)
    raise AssertionError(f"Job {job_id} did not complete")


async def assert_no_patch(session, state):
    assert "artifacts" not in state, state
    for template in (MANIFEST_URI, DATAPACK_URI):
        uri = template.format(job_id=state["job_id"])
        try:
            await session.read_resource(uri)
        except McpError:
            continue
        raise AssertionError(f"Unexpected patch resource for {state['job_id']}")


async def read_one(session, uri, expected_type, mime):
    resource = (await session.read_resource(uri)).contents
    assert len(resource) == 1 and isinstance(resource[0], expected_type) and resource[0].mimeType == mime, resource
    return resource[0]


def verify_cli(source, cli_output, manifest, datapack):
    subprocess.run([sys.executable, str(ROOT / "mce.py"), "export-patch", str(source / CASE), "--out", str(cli_output)],
                   check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    filename = manifest["datapack"]["filename"]
    assert json.loads((cli_output / "patch.json").read_text(encoding="utf-8")) == manifest["patch"]
    assert datapack == (source / PATCH_RECORD / filename).read_bytes()
    with ZipFile(io.BytesIO(datapack)) as streamed, ZipFile(cli_output / filename) as cli:
        assert sorted(streamed.namelist()) == sorted(cli.namelist())
        assert all(streamed.read(name) == cli.read(name) for name in cli.namelist())
        assert json.loads(streamed.read("pack.mcmeta"))["pack"]["pack_format"] == 15


async def check(source, temp):
    archived = temp / "recorded"
    archived.mkdir()
    for folder in (CASE, PATCH_RECORD):
        shutil.copytree(source / folder, archived / folder)
    parameters = StdioServerParameters(
        command=sys.executable, args=["-u", str(ROOT / "mcp_stdio.py")],
        env={**os.environ, "MCE_EVIDENCE_ROOT": str(archived), "MCE_JOB_ROOT": str(temp / "jobs"), "MCE_OFFLINE": "1"},
    )
    async with stdio_client(parameters) as (rx, tx):
        async with ClientSession(rx, tx) as session:
            initial = await session.initialize()
            tools = {tool.name: set(tool.inputSchema["properties"]) for tool in (await session.list_tools()).tools}
            assert {"design_solve": {"case"}, "design_validate": {"case"}, "job_get": {"job_id"}}.items() <= tools.items()
            templates = {r.uriTemplate: r.mimeType for r in (await session.list_resource_templates()).resourceTemplates}
            assert templates[MANIFEST_URI] == "application/json" and templates[DATAPACK_URI] == "application/zip"
            invalid = await session.call_tool("design_validate", {"case": "../furnace-receiver-patch"})
            assert invalid.isError

            solved = await complete(session, "design_solve")
            plan = await read_one(session, f"mce://jobs/{solved['job_id']}/report", TextResourceContents, "application/json")
            assert solved["result"]["status"] == json.loads(plan.text)["status"] == "CANDIDATES"
            await assert_no_patch(session, solved)

            validated = await complete(session, "design_validate")
            result = validated["result"]
            assert result["status"] == "PASS" and result["evidence_mode"] == "recorded", validated
            result_record = await read_one(session, f"mce://jobs/{validated['job_id']}/report", TextResourceContents,
                                           "application/json")
            report = json.loads(result_record.text)
            assert report["status"] == "PASS" and report["winner"] == result["winner"]
            links = validated["artifacts"]["receiver_patch"]
            record = await read_one(session, links["manifest_uri"], TextResourceContents, "application/json")
            manifest = json.loads(record.text)
            content = await read_one(session, links["datapack_uri"], BlobResourceContents, "application/zip")
            datapack = base64.b64decode(content.blob, validate=True)
            assert len(datapack) == manifest["datapack"]["size_bytes"]
            assert hashlib.sha256(datapack).hexdigest() == manifest["datapack"]["sha256"]
            assert manifest["patch"]["profile"] == "java-1.20.1"
            assert manifest["patch"]["source"]["diagnosis_trace_sha256"] == report["native_baseline"]["trace_sha256"]
            assert manifest["patch"]["source"]["verification_trace_sha256"] == report["verification_trace_sha256"]
            assert manifest["patch"]["preconditions"]["empty_inventory"]
            assert manifest["entrypoint"]["command_template"].endswith("run function mce_furnace_patch:apply")
            assert manifest["application_evidence"] == result["patch_application"]
            assert result["patch_application"]["status"] == "VERIFIED"
            assert result["patch_application"]["fuel"] == {"west": 8, "east": 8}
            verify_cli(source, temp / "cli", manifest, datapack)

            negative = {}
            for name, relative, expected in (
                ("missing_native_trace", f"{CASE}/verification/game.jsonl", "INCONCLUSIVE"),
                ("missing_application_trace", f"{PATCH_RECORD}/game.jsonl", "PASS"),
            ):
                path = archived / relative
                withheld = path.with_suffix(".withheld")
                path.rename(withheld)
                try:
                    state = await complete(session, "design_validate")
                    assert state["result"]["status"] == expected, state
                    if name == "missing_application_trace":
                        assert state["result"]["patch_application"]["status"] == "INCONCLUSIVE"
                    await assert_no_patch(session, state)
                    negative[name] = {"validation_status": expected, "both_resources_denied": True}
                finally:
                    withheld.rename(path)

    return {"protocol": initial.protocolVersion, "case": CASE,
            "solve": {"status": "CANDIDATES", "both_resources_denied": True},
            "validate": result, "manifest": manifest,
            "blob_mime_type": content.mimeType, "matches_applied_bytes": True, "matches_cli_manifest_and_members": True,
            "negative": negative}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, default=ROOT / "evidence")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="mce-mcp-receiver-") as directory:
        result = asyncio.run(asyncio.wait_for(check(args.evidence.resolve(), Path(directory)), timeout=90))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
