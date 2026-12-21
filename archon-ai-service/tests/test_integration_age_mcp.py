"""Live integration tests for Apache AGE graph integrity and FastMCP E2E (ARCH-54).

Requires the running defense stack:
    docker compose -f compose.defense.yaml up -d --wait db core ai

Set ARCHON_INTEGRATION_REQUIRED=1 to fail instead of skipping when the stack is down.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import os
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from fastmcp import Client

from archon_ai.core_client import CoreHttpClient
from archon_ai.extract import extract_directory
from archon_ai.mcp_server import create_mcp_server

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[2]
DEMO_REPOS = REPO_ROOT / "demo-repos"
GOLDEN_FIXTURE = REPO_ROOT / "docs" / "architecture" / "contracts" / "fixtures" / "sample-ecommerce.json"

CORE_URL = os.getenv("ARCHON_CORE_URL", "http://127.0.0.1:18080").rstrip("/")
DB_DSN = os.getenv("ARCHON_DB_DSN", "postgresql://postgres:defense@127.0.0.1:15455/archon")
MCP_URL = os.getenv("ARCHON_MCP_URL", "http://127.0.0.1:8765/mcp")
INTEGRATION_REQUIRED = os.getenv("ARCHON_INTEGRATION_REQUIRED", "0") == "1"


def _parse_agtype(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if text.endswith("::vertex") or text.endswith("::edge") or text.endswith("::path"):
            text = text.rsplit("::", 1)[0]
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text
    return value


def _load_defense_examples() -> list[dict[str, Any]]:
    spec = importlib.util.spec_from_file_location("defense_check", REPO_ROOT / "defense" / "check.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.examples()


def _demo_wire_payloads() -> list[dict[str, Any]]:
    return [p.to_wire_dict() for p in extract_directory(DEMO_REPOS)]


def _unavailable_action(reason: str) -> None:
    if INTEGRATION_REQUIRED:
        pytest.fail(f"ARCHON_INTEGRATION_REQUIRED=1 and live defense stack is unavailable: {reason}")
    pytest.skip(
        "Live defense stack is not running. "
        "Start Docker Desktop and run: docker compose -f compose.defense.yaml up -d --wait db core ai "
        f"({reason})"
    )


@dataclass
class LiveEnv:
    http: httpx.Client
    conn: psycopg.Connection[Any]
    cypher: Callable[[str, str], list[tuple[Any, ...]]]

    def clear_snapshots(self) -> None:
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM public.edge_facts")
            cur.execute("DELETE FROM public.snapshots")
            cur.execute("SET search_path = ag_catalog, public")
            cur.execute(
                "SELECT * FROM cypher('tenant_demo', $$ MATCH (n:Service) DETACH DELETE n $$) AS (v agtype)"
            )
        self.conn.commit()

    def ingest_payload(self, payload: dict[str, Any], expected_status: int = 200) -> httpx.Response:
        resp = self.http.post(f"{CORE_URL}/api/v1/ingest", json=payload)
        assert resp.status_code == expected_status, (
            f"Expected HTTP {expected_status}, got {resp.status_code}: {resp.text}"
        )
        return resp

    def reset_and_ingest(self, payloads: list[dict[str, Any]]) -> None:
        self.clear_snapshots()
        for payload in payloads:
            self.ingest_payload(payload)

    def fetch_edge_facts(self) -> dict[int, dict[str, Any]]:
        with self.conn.cursor() as cur:
            cur.execute("SELECT idx, payload FROM public.edge_facts ORDER BY idx")
            return {int(row[0]): row[1] for row in cur.fetchall()}

    def assert_graph_integrity(self, expected_slugs: set[str], expected_edge_count: int) -> list[tuple[Any, ...]]:
        slug_rows = self.cypher("MATCH (n:Service) RETURN n.slug", "slug agtype")
        slugs = [_parse_agtype(r[0]) for r in slug_rows]
        assert len(slugs) == len(expected_slugs), f"Unexpected node count: {slugs}"
        assert set(slugs) == expected_slugs, f"Expected {expected_slugs}, got {set(slugs)}"

        dup_rows = self.cypher(
            "MATCH (n:Service) WITH n.slug AS s, count(n) AS c WHERE c > 1 RETURN s, c",
            "slug agtype, cnt agtype",
        )
        assert dup_rows == [], f"Duplicate :Service nodes found: {dup_rows}"

        dangling_rows = self.cypher(
            "MATCH (a)-[e:RESOLVES_TO]->(b) WHERE a.slug IS NULL OR b.slug IS NULL RETURN e.idx",
            "idx agtype",
        )
        assert dangling_rows == [], f"Dangling :RESOLVES_TO edges found: {dangling_rows}"

        edge_rows = self.cypher(
            "MATCH (a:Service)-[e:RESOLVES_TO]->(b:Service) "
            "RETURN a.slug, b.slug, e.idx ORDER BY e.idx",
            "src agtype, dst agtype, idx agtype",
        )
        assert len(edge_rows) == expected_edge_count, (
            f"Expected {expected_edge_count} :RESOLVES_TO edges, got {len(edge_rows)}: {edge_rows}"
        )

        edge_facts = self.fetch_edge_facts()
        assert len(edge_facts) == expected_edge_count

        parsed_edges: list[tuple[str, str, int]] = []
        for src_raw, dst_raw, idx_raw in edge_rows:
            src = _parse_agtype(src_raw)
            dst = _parse_agtype(dst_raw)
            idx = int(_parse_agtype(idx_raw))
            assert idx in edge_facts, f"Edge idx {idx} missing from public.edge_facts"
            fact = edge_facts[idx]
            assert fact["source"] == src, f"Edge {idx} source mismatch: graph={src}, fact={fact['source']}"
            assert fact["target"] == dst, f"Edge {idx} target mismatch: graph={dst}, fact={fact['target']}"
            parsed_edges.append((src, dst, idx))

        return parsed_edges


@pytest.fixture(scope="module")
def live_env() -> Iterator[LiveEnv]:
    http = httpx.Client(timeout=15.0)
    try:
        health = http.get(f"{CORE_URL}/health")
        if health.status_code != 200:
            _unavailable_action(f"{CORE_URL}/health returned {health.status_code}")
    except httpx.HTTPError as exc:
        http.close()
        _unavailable_action(f"core API {CORE_URL}: {exc}")

    try:
        conn = psycopg.connect(DB_DSN, autocommit=False)
    except Exception as exc:  # noqa: BLE001
        http.close()
        _unavailable_action(f"PostgreSQL {DB_DSN}: {exc}")

    try:
        with conn.cursor() as cur:
            cur.execute("SET search_path = ag_catalog, public")
            cur.execute("SELECT 1 FROM ag_catalog.ag_graph WHERE name = 'tenant_demo'")
            if cur.fetchone() is None:
                _unavailable_action("AGE graph 'tenant_demo' does not exist")
        conn.commit()
    except Exception:
        conn.close()
        http.close()
        raise

    def cypher(query: str, cols: str) -> list[tuple[Any, ...]]:
        with conn.cursor() as cur:
            cur.execute("SET search_path = ag_catalog, public")
            cur.execute(f"SELECT * FROM cypher('tenant_demo', $$ {query} $$) AS ({cols})")
            rows = cur.fetchall()
        conn.commit()
        return rows

    env = LiveEnv(http=http, conn=conn, cypher=cypher)
    try:
        yield env
    finally:
        # Restore clean demo-repos state so defense stand remains ready for demos.
        try:
            env.reset_and_ingest(_demo_wire_payloads())
        finally:
            conn.close()
            http.close()


def _mcp_server_reachable() -> bool:
    try:
        with httpx.Client(timeout=2.0) as client:
            resp = client.get(MCP_URL)
            # Streamable HTTP MCP endpoints typically return 400/405/406 on bare GET when alive.
            return resp.status_code < 500
    except httpx.HTTPError:
        return False


async def _open_mcp_client() -> AsyncIterator[Client[Any]]:
    if _mcp_server_reachable():
        async with Client(MCP_URL) as session:
            yield session
        return

    with CoreHttpClient(base_url=CORE_URL, timeout=15.0) as core:
        mcp = create_mcp_server(client=core)
        async with Client(mcp) as session:
            yield session


def test_ingest_golden_dataset_sample_ecommerce_and_age_integrity(live_env: LiveEnv) -> None:
    extraction = json.loads(GOLDEN_FIXTURE.read_text(encoding="utf-8"))
    payload = {
        "extraction": extraction,
        "endpoints": [
            {
                "method": "POST",
                "path": "/api/v1/orders",
                "file": "order-service/openapi.yaml",
                "line": 8,
            }
        ],
        "doc_mentions": [
            {
                "method": "POST",
                "path": "/api/v1/orders",
                "file": "order-service/docs/ARCHITECTURE.md",
                "line": 5,
            }
        ],
        "topics": [],
    }

    live_env.clear_snapshots()
    resp = live_env.ingest_payload(payload, expected_status=200)
    assert resp.json() == {"product": "order-service"}

    # Invalid payloads must be rejected with HTTP 400 by the Kotlin core schema validator.
    bad_empty = {**payload, "extraction": {}}
    live_env.ingest_payload(bad_empty, expected_status=400)

    bad_extraction = copy.deepcopy(extraction)
    bad_extraction["product"]["evidence_files"] = []
    live_env.ingest_payload({**payload, "extraction": bad_extraction}, expected_status=400)

    live_env.assert_graph_integrity(expected_slugs={"order-service"}, expected_edge_count=0)

    cycles = live_env.cypher(
        "MATCH (a:Service)-[:RESOLVES_TO*1..5]->(a) RETURN a.slug",
        "slug agtype",
    )
    assert cycles == [], f"Unexpected cycle on single-repo fixture: {cycles}"


def test_ingest_demo_repos_and_age_graph_integrity(live_env: LiveEnv) -> None:
    live_env.reset_and_ingest(_demo_wire_payloads())
    live_env.assert_graph_integrity(
        expected_slugs={"order-service", "billing-service", "notification-service"},
        expected_edge_count=4,
    )

    cycle_rows = live_env.cypher(
        "MATCH (a:Service)-[:RESOLVES_TO]->(b:Service)-[:RESOLVES_TO]->(a) RETURN a.slug, b.slug",
        "a agtype, b agtype",
    )
    cycle_pairs = {(_parse_agtype(a), _parse_agtype(b)) for a, b in cycle_rows}
    assert ("order-service", "billing-service") in cycle_pairs
    assert ("billing-service", "order-service") in cycle_pairs


def test_acyclic_fixture_has_no_cycles_in_age(live_env: LiveEnv) -> None:
    live_env.reset_and_ingest(_load_defense_examples())
    live_env.assert_graph_integrity(
        expected_slugs={"order-service", "billing-service", "notification-service"},
        expected_edge_count=2,
    )

    cycles = live_env.cypher(
        "MATCH (a:Service)-[:RESOLVES_TO*1..5]->(a) RETURN a.slug",
        "slug agtype",
    )
    assert cycles == [], f"Unexpected cycles in acyclic fixture: {cycles}"


@pytest.mark.asyncio
async def test_mcp_get_service_contract_matches_graph(live_env: LiveEnv) -> None:
    live_env.reset_and_ingest(_demo_wire_payloads())
    core_service = live_env.http.get(f"{CORE_URL}/api/v1/services/billing-service").raise_for_status().json()

    async for session in _open_mcp_client():
        full_res = await session.call_tool("get_service_contract", {"service_id": "billing-service"})
        full_data = json.loads(full_res.content[0].text)
        assert full_data["id"] == core_service["id"]
        assert full_data["driftStatus"] == core_service["driftStatus"]
        assert full_data["contracts"] == core_service["contracts"]

        filtered_res = await session.call_tool(
            "get_service_contract",
            {"service_id": "billing-service", "endpoint": "/api/v1/invoices"},
        )
        filtered = json.loads(filtered_res.content[0].text)
        assert filtered["service"] == "billing-service"
        assert [c["method"] for c in filtered["contracts"]] == ["POST"]

        missing_res = await session.call_tool("get_service_contract", {"service_id": "nonexistent"})
        missing = json.loads(missing_res.content[0].text)
        assert missing["error"] == "CoreNotFoundError"


@pytest.mark.asyncio
async def test_mcp_service_overview_resources_match_age_graph(live_env: LiveEnv) -> None:
    live_env.reset_and_ingest(_demo_wire_payloads())
    age_slugs = {
        _parse_agtype(r[0])
        for r in live_env.cypher("MATCH (n:Service) RETURN n.slug", "slug agtype")
    }
    assert age_slugs == {"order-service", "billing-service", "notification-service"}

    async for session in _open_mcp_client():
        services_res = await session.read_resource("archon://services")
        services_list = json.loads(services_res[0].text)
        assert {s["id"] for s in services_list} == age_slugs

        for slug in sorted(age_slugs):
            core_svc = live_env.http.get(f"{CORE_URL}/api/v1/services/{slug}").raise_for_status().json()
            overview_res = await session.read_resource(f"archon://services/{slug}/overview")
            overview = json.loads(overview_res[0].text)
            assert overview == core_svc

            age_targets = {
                _parse_agtype(r[0])
                for r in live_env.cypher(
                    f"MATCH (:Service {{slug: '{slug}'}})-[:RESOLVES_TO]->(dst:Service) "
                    "RETURN DISTINCT dst.slug",
                    "dst agtype",
                )
            }
            overview_targets = {call["target"] for call in overview["outgoingCalls"]}
            assert overview_targets == age_targets, (
                f"Outgoing targets mismatch for {slug}: mcp={overview_targets}, age={age_targets}"
            )


@pytest.mark.asyncio
async def test_mcp_find_dependents_and_check_drift_match_age_and_core(live_env: LiveEnv) -> None:
    live_env.reset_and_ingest(_demo_wire_payloads())

    age_dependents = {
        _parse_agtype(r[0])
        for r in live_env.cypher(
            "MATCH (src:Service)-[:RESOLVES_TO*1..2]->(dst:Service {slug: 'billing-service'}) "
            "WHERE src.slug <> dst.slug RETURN DISTINCT src.slug",
            "src agtype",
        )
    }
    assert age_dependents == {"order-service", "notification-service"}

    core_findings = live_env.http.get(f"{CORE_URL}/api/v1/findings").raise_for_status().json()
    core_billing_findings = (
        live_env.http.get(f"{CORE_URL}/api/v1/findings", params={"serviceId": "billing-service"})
        .raise_for_status()
        .json()
    )

    async for session in _open_mcp_client():
        impact_res = await session.call_tool(
            "find_dependents",
            {"product": "billing-service", "depth": 2},
        )
        impact = json.loads(impact_res.content[0].text)
        mcp_dependents = {d["product"] for d in impact["dependents"]}
        assert mcp_dependents == age_dependents
        for dep in impact["dependents"]:
            assert dep["evidence_files"]

        drift_res = await session.call_tool("check_drift", {})
        drift = json.loads(drift_res.content[0].text)
        assert drift["has_drift"] is True
        assert drift["count"] == len(core_findings) == 2
        assert {f["id"] for f in drift["findings"]} == {f["id"] for f in core_findings}
        for finding in drift["findings"]:
            assert finding["evidence_files"]

        billing_findings_res = await session.read_resource("archon://findings/billing-service")
        billing_findings = json.loads(billing_findings_res[0].text)
        assert len(billing_findings) == len(core_billing_findings) == 1
        assert {f["id"] for f in billing_findings} == {f["id"] for f in core_billing_findings}
