"""Tests for CoreHttpClient, thin FastMCP server, and CLI commands."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastmcp import Client

from archon_ai.cli import main as cli_main
from archon_ai.core_client import (
    CoreHttpClient,
    CoreNotFoundError,
    CoreUnavailableError,
    CoreValidationError,
)
from archon_ai.mcp_server import create_mcp_server

REPO_ROOT = Path(__file__).resolve().parents[2]
DEMO_REPOS = REPO_ROOT / "demo-repos"

SAMPLE_SERVICES = [
    {
        "id": "billing-service",
        "name": "Billing & Payments",
        "owner": "Payments Core",
        "stack": "java",
        "driftStatus": "drift_detected",
        "dependenciesCount": 1,
        "endpoints": ["POST /api/v1/invoices", "GET /api/v1/invoices/{id}"],
        "brokerTopics": ["order.paid"],
        "databases": ["billing-db"],
        "outgoingCalls": [
            {"target": "order-service", "protocol": "HTTP", "contract": "GET /api/v1/orders/{id}"}
        ],
        "contracts": [
            {
                "service": "billing-service",
                "endpoint": "/api/v1/invoices",
                "method": "POST",
                "protocol": "HTTP",
                "description": "billing-service/openapi.yaml:7",
                "docStatus": "DOCUMENTED",
            },
            {
                "service": "billing-service",
                "endpoint": "/api/v1/invoices/{id}",
                "method": "GET",
                "protocol": "HTTP",
                "description": "billing-service/openapi.yaml:14",
                "docStatus": "DOCUMENTED",
            }
        ],
    },
    {
        "id": "order-service",
        "name": "Order Management",
        "owner": "Checkout Team",
        "stack": "kotlin",
        "driftStatus": "in_sync",
        "dependenciesCount": 1,
        "endpoints": ["POST /api/v1/orders"],
        "brokerTopics": [],
        "databases": ["order-db"],
        "outgoingCalls": [],
        "contracts": [],
    },
]

SAMPLE_FINDINGS = [
    {
        "id": "f-1",
        "serviceId": "billing-service",
        "title": "Устаревшая ссылка на POST /api/v1/payments/legacy",
        "category": "API_DRIFT",
        "severity": "HIGH",
        "status": "NEW",
        "createdAt": "2026-12-20T10:00:00Z",
        "evidence": {
            "verdict": "Документация ссылается на операцию, которой нет в OpenAPI.",
            "docFile": "billing-service/docs/ARCHITECTURE.md:9",
            "docQuote": "POST /api/v1/payments/legacy",
        },
        "evidence_files": ["billing-service/docs/ARCHITECTURE.md:9"],
    }
]

SAMPLE_IMPACT = {
    "product": "billing-service",
    "depth": 2,
    "dependents": [
        {
            "product": "order-service",
            "path": ["order-service", "billing-service"],
            "evidence_files": [
                "order-service/src/main/kotlin/com/acme/order/client/BillingClient.kt:9"
            ],
        }
    ],
}


def _make_mock_transport(
    *, findings: list[dict[str, Any]] | None = None
) -> httpx.MockTransport:
    active_findings = SAMPLE_FINDINGS if findings is None else findings

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path == "/api/v1/ingest":
            body = json.loads(request.content.decode())
            return httpx.Response(200, json={"product": body["extraction"]["product"]["slug"]})
        if path == "/api/v1/services":
            return httpx.Response(200, json=SAMPLE_SERVICES)
        if path == "/api/v1/services/billing-service":
            return httpx.Response(200, json=SAMPLE_SERVICES[0])
        if path == "/api/v1/services/order-service":
            return httpx.Response(200, json=SAMPLE_SERVICES[1])
        if path.startswith("/api/v1/services/"):
            return httpx.Response(404, text="Not found")
        if path == "/api/v1/findings":
            svc = request.url.params.get("serviceId")
            data = [f for f in active_findings if not svc or f["serviceId"] == svc]
            return httpx.Response(200, json=data)
        if path == "/api/v1/impact":
            product = request.url.params.get("product")
            depth = int(request.url.params.get("depth", "1"))
            if product == "missing":
                return httpx.Response(404, text="Not found")
            if depth < 1 or depth > 5:
                return httpx.Response(400, text="Invalid depth")
            return httpx.Response(
                200,
                json={**SAMPLE_IMPACT, "product": product, "depth": depth},
            )
        return httpx.Response(404, text="Unknown route")

    return httpx.MockTransport(handler)


def test_core_client_happy_and_errors() -> None:
    with CoreHttpClient(transport=_make_mock_transport()) as client:
        assert len(client.get_services()) == 2
        assert client.get_service("billing-service")["id"] == "billing-service"
        assert client.get_impact("billing-service", depth=2)["dependents"][0]["product"] == "order-service"
        assert len(client.get_findings(service_id="billing-service")) == 1

        with pytest.raises(CoreNotFoundError):
            client.get_service("missing")
        with pytest.raises(CoreValidationError):
            client.get_impact("billing-service", depth=6)

    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with CoreHttpClient(transport=httpx.MockTransport(boom)) as down_client:
        with pytest.raises(CoreUnavailableError):
            down_client.get_services()


@pytest.mark.asyncio
async def test_fastmcp_tools_and_resources() -> None:
    with CoreHttpClient(transport=_make_mock_transport()) as client:
        mcp = create_mcp_server(client=client)
        async with Client(mcp) as session:
            impact_res = await session.call_tool(
                "find_dependents", {"product": "billing-service", "depth": 2}
            )
            impact = json.loads(impact_res.content[0].text)
            assert impact["dependents"][0]["product"] == "order-service"
            assert impact["dependents"][0]["evidence_files"]

            drift_res = await session.call_tool(
                "check_drift", {"service_id": "billing-service"}
            )
            drift = json.loads(drift_res.content[0].text)
            assert drift["has_drift"] is True
            assert drift["count"] == 1

            contract_res = await session.call_tool(
                "get_service_contract",
                {"service_id": "billing-service", "endpoint": "/api/v1/invoices"},
            )
            contract = json.loads(contract_res.content[0].text)
            assert [c["method"] for c in contract["contracts"]] == ["POST"]
            for path, count in [("/api/v1/invoices/", 1), ("/api/v1/inv", 0), ("/", 0)]:
                result = await session.call_tool(
                    "get_service_contract", {"service_id": "billing-service", "endpoint": path}
                )
                assert len(json.loads(result.content[0].text)["contracts"]) == count

            missing_res = await session.call_tool(
                "get_service_contract", {"service_id": "missing"}
            )
            missing = json.loads(missing_res.content[0].text)
            assert missing["error"] == "CoreNotFoundError"

            svc_res = await session.read_resource("archon://services/billing-service/overview")
            svc = json.loads(svc_res[0].text)
            assert svc["driftStatus"] == "drift_detected"

            findings_res = await session.read_resource("archon://findings/billing-service")
            findings = json.loads(findings_res[0].text)
            assert len(findings) == 1


def test_cli_extract_and_offline_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out_dir = tmp_path / "out"
    rc = cli_main(["extract", str(DEMO_REPOS), "--all", "--out", str(out_dir)])
    assert rc == 0
    assert (out_dir / "order-service.json").is_file()
    assert (out_dir / "billing-service.json").is_file()
    assert (out_dir / "notification-service.json").is_file()

    rc_dry = cli_main(["ingest", str(DEMO_REPOS), "--all", "--dry-run"])
    assert rc_dry == 0

    rc_drift = cli_main(["report", "--offline", str(DEMO_REPOS)])
    out = capsys.readouterr().out
    assert rc_drift == 1
    assert "DRIFT DETECTED" in out
    assert "billing-service/docs/ARCHITECTURE.md:9" in out

    rc_clean = cli_main(
        ["report", "--offline", str(DEMO_REPOS), "--service", "notification-service"]
    )
    assert rc_clean == 0


def test_cli_online_report_exit_codes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        "archon_ai.cli.CoreHttpClient",
        lambda base_url, timeout=15.0: CoreHttpClient(
            base_url=base_url, timeout=timeout, transport=_make_mock_transport()
        ),
    )
    rc_drift = cli_main(["report", "--core-url", "http://mock"])
    assert rc_drift == 1
    assert "billing-service/docs/ARCHITECTURE.md:9" in capsys.readouterr().out

    rc_nofail = cli_main(["report", "--core-url", "http://mock", "--no-fail-on-drift"])
    assert rc_nofail == 0

    monkeypatch.setattr(
        "archon_ai.cli.CoreHttpClient",
        lambda base_url, timeout=15.0: CoreHttpClient(
            base_url=base_url, timeout=timeout, transport=_make_mock_transport(findings=[])
        ),
    )
    rc_ok = cli_main(["report", "--core-url", "http://mock"])
    assert rc_ok == 0
    assert "IN SYNC" in capsys.readouterr().out
