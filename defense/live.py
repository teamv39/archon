"""Run inside the ai container. Only writes snapshots for the three demo services."""
import asyncio
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import httpx
from fastmcp import Client

SOURCE = Path("/demo-repos")


def ingest(path):
    subprocess.run(["archon-ai", "ingest", str(path), "--all"], check=True)


def correct(path, count):
    billing = path / "billing-service/docs/ARCHITECTURE.md"
    lines = billing.read_text(encoding="utf-8").splitlines(keepends=True)
    billing.write_text("".join(line for line in lines if "/payments/legacy" not in line), encoding="utf-8")
    if count == 2:
        orders = path / "order-service/docs/ARCHITECTURE.md"
        with orders.open("a", encoding="utf-8") as doc:
            doc.write("\n- `DELETE /api/v1/orders/{id}/force` — принудительное удаление заказа.\n")


async def check():
    with httpx.Client(base_url="http://frontend/api/", timeout=15) as portal:
        portal.post("auth/login", json={"username": "admin", "password": "password123"}).raise_for_status()
        async with Client("http://127.0.0.1:8765/mcp") as mcp:
            async def tool(name, **kwargs):
                result = await mcp.call_tool(name, kwargs)
                return json.loads(result.content[0].text)

            try:
                for count in (0, 1, 2):
                    with tempfile.TemporaryDirectory() as temp:
                        path = Path(temp) / "demo-repos"
                        shutil.copytree(SOURCE, path)
                        if count:
                            correct(path, count)
                        ingest(path)
                    findings = portal.get("findings").raise_for_status().json()
                    drift = await tool("check_drift")
                    report = subprocess.run(["archon-ai", "report"], capture_output=True, text=True)
                    print(f"Portal: {len(findings)}, MCP: {drift['count']}, CLI exit: {report.returncode}", flush=True)
                    assert len(findings) == drift["count"] == 2 - count
                    assert {f["id"] for f in findings} == {f["id"] for f in drift["findings"]}
                    assert report.returncode == int(count < 2), report.stderr
                    for finding in findings:
                        assert finding["evidence_files"][0] in report.stdout
                    result = await tool("find_dependents", product="billing-service", depth=2)
                    assert {d["product"] for d in result["dependents"]} == {"notification-service", "order-service"}
                    contract = await tool("get_service_contract", service_id="billing-service", endpoint="/api/v1/invoices")
                    assert [c["method"] for c in contract["contracts"]] == ["POST"]
                    canvas = portal.get("diagrams/c4?level=container").raise_for_status().json()
                    assert len(canvas["nodes"]) == 3 and len(canvas["edges"]) == 4
                    assert sum(node["data"]["driftCount"] for node in canvas["nodes"]) == 2 - count
            finally:
                ingest(SOURCE)
    print("OK: HTTP MCP, portal, impact, exact filter, CLI and repeated ingest")


if __name__ == "__main__":
    if sys.argv[1:] == ["fix"]:
        with tempfile.TemporaryDirectory() as temp:
            copy = Path(temp) / "demo-repos"
            shutil.copytree(SOURCE, copy)
            correct(copy, 2)
            ingest(copy)
    elif sys.argv[1:] == ["check"]:
        asyncio.run(check())
    else:
        sys.exit("Usage: python /live.py check|fix")
