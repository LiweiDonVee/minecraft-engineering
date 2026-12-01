"""Solve a different order, run Minecraft, and retrieve the verified build over MCP stdio."""

import argparse
import asyncio
import base64
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import BlobResourceContents, TextResourceContents


ROOT = Path(__file__).resolve().parents[2]


async def run_job(session, tool, arguments, timeout):
    submitted = await session.call_tool(tool, arguments)
    if submitted.isError:
        raise RuntimeError(submitted.content)
    job = submitted.structuredContent["job_id"]
    expires = time.monotonic() + timeout
    while time.monotonic() < expires:
        reply = await session.call_tool("job_get", {"job_id": job})
        state = reply.structuredContent
        if state["status"] == "COMPLETED":
            return state
        if state["status"] not in {"QUEUED", "RUNNING"}:
            raise RuntimeError(state)
        await asyncio.sleep(0.25)
    raise TimeoutError(f"{tool} did not finish: {job}")


async def verify(target, timeout, offline):
    order = json.loads(Path(__file__).with_name("holdout.json").read_bytes())
    environment = {**os.environ, "MCE_JOB_ROOT": str(target / "jobs"), "MCE_OFFLINE": "1" if offline else "0"}
    parameters = StdioServerParameters(command=sys.executable, args=["-u", str(ROOT / "mcp_stdio.py")], env=environment)
    async with stdio_client(parameters) as (incoming, outgoing):
        async with ClientSession(incoming, outgoing) as session:
            await session.initialize()
            solved = await run_job(session, "production_solve", order, timeout)
            plan = solved["result"]["layout"]
            assert plan["order"] == order and plan["selected"]["furnaces"] == 4
            denied = await session.call_tool("production_validate", {"solve_job_id": "not-a-job"})
            assert denied.isError
            validated = await run_job(session, "production_validate", {"solve_job_id": solved["job_id"]}, timeout)
            assert validated["result"]["status"] == "PASS" and validated["result"]["order"] == order
            uris = validated["artifacts"]["production_build"]
            manifest, = (await session.read_resource(uris["manifest_uri"])).contents
            blueprint, = (await session.read_resource(uris["litematic_uri"])).contents
            report, = (await session.read_resource(f"mce://jobs/{validated['job_id']}/report")).contents
            assert isinstance(manifest, TextResourceContents) and isinstance(report, TextResourceContents)
            assert isinstance(blueprint, BlobResourceContents)
            data = base64.b64decode(blueprint.blob, validate=True)
            build, native = json.loads(manifest.text), json.loads(report.text)
            digest = hashlib.sha256(data).hexdigest()
            assert digest == build["blueprint_sha256"] == native["build"]["sha256"]
            assert build["fixture_sha256"] == native["header"]["fixtureSha256"]
            assert build["order"] == native["order"] == order
            assert data == (Path(validated["directory"]) / "smooth-stone.litematic").read_bytes()
            print(f"PASS: MCP solve, native replay and verified projection of {order['quantity']} items")
            print(json.dumps(native["trials"], indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="Keep the local MCP job directories here")
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    if args.out is not None:
        asyncio.run(verify(args.out.resolve(), args.timeout, args.offline))
    else:
        with tempfile.TemporaryDirectory(prefix="mce-production-") as folder:
            asyncio.run(verify(Path(folder), args.timeout, args.offline))
