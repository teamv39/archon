"""Tests for Layer 0 deterministic extractor and defense/contract.md strict wire format."""

from __future__ import annotations

from pathlib import Path

from archon_ai.contracts import validate_extraction_schema
from archon_ai.extract import extract_directory
from archon_ai.report import _resolve_offline, build_offline_report

REPO_ROOT = Path(__file__).resolve().parents[2]
DEMO_REPOS = REPO_ROOT / "demo-repos"

ALLOWED_TOP_KEYS = {"extraction", "endpoints", "doc_mentions", "topics"}
EXACT_OP_KEYS = {"method", "path", "file", "line"}


def _assert_evidence_exists(evidence_ref: str) -> None:
    if ":" in evidence_ref:
        rel_path, line_part = evidence_ref.rsplit(":", 1)
        start_line = int(line_part.split("-", 1)[0])
        assert start_line >= 1
    else:
        rel_path = evidence_ref
    full_path = DEMO_REPOS / rel_path
    assert full_path.is_file(), f"Missing evidence file: {full_path} (from {evidence_ref})"


def test_extract_all_demo_services_strict_contract() -> None:
    payloads = extract_directory(DEMO_REPOS)
    by_slug = {p.extraction.product.slug: p for p in payloads}
    assert set(by_slug.keys()) == {"billing-service", "notification-service", "order-service"}

    for slug, payload in by_slug.items():
        wire = payload.to_wire_dict()
        # Strict kotlinx.serialization compatibility (ignoreUnknownKeys = false)
        assert set(wire.keys()).issubset(ALLOWED_TOP_KEYS), f"Extra keys in {slug}: {wire.keys()}"
        assert "extraction" in wire
        assert "endpoints" in wire
        assert "doc_mentions" in wire

        validate_extraction_schema(wire["extraction"])

        for op in wire["endpoints"] + wire["doc_mentions"]:
            assert set(op.keys()) == EXACT_OP_KEYS, f"Unexpected op keys in {slug}: {op}"
            assert isinstance(op["line"], int) and op["line"] > 0
            _assert_evidence_exists(f"{op['file']}:{op['line']}")

        for ev in payload.extraction.product.evidence_files:
            _assert_evidence_exists(ev)
        for rel in payload.extraction.relationships or []:
            for ev in rel.evidence_files:
                _assert_evidence_exists(ev)


def test_resolved_edges_and_shared_db_and_topics() -> None:
    payloads = extract_directory(DEMO_REPOS)
    by_slug = {p.extraction.product.slug: p for p in payloads}

    # Topics extracted deterministically
    assert by_slug["billing-service"].topics == ["order.paid"]

    # Shared DB defect captured in relationships
    for svc in ("order-service", "billing-service"):
        rels = by_slug[svc].extraction.relationships or []
        assert any(
            r.target == "external:auth-db" and r.kind == "data" for r in rels
        ), f"Expected auth-db direct access in {svc}"

    # Exact Model.kt resolve() semantics
    edges = _resolve_offline(payloads)
    triples = {(e["source"], e["target"], e["label"]) for e in edges}
    assert ("order-service", "billing-service", "POST /api/v1/invoices") in triples
    assert ("billing-service", "order-service", "GET /api/v1/orders/{id}") in triples
    assert ("notification-service", "billing-service", "order.paid") in triples
    assert ("notification-service", "order-service", "GET /api/v1/orders/{id}") in triples


def test_offline_structural_drift_report() -> None:
    markdown, has_drift = build_offline_report(DEMO_REPOS, depth=2)
    assert has_drift is True
    assert "DELETE /api/v1/orders/{id}/force" in markdown
    assert "order-service/openapi.yaml:" in markdown
    assert "POST /api/v1/payments/legacy" in markdown
    assert "billing-service/docs/ARCHITECTURE.md:" in markdown
    assert "DRIFT DETECTED (2)" in markdown

    # Clean service has zero drift
    clean_md, clean_drift = build_offline_report(
        DEMO_REPOS, service_filter="notification-service", depth=2
    )
    assert clean_drift is False
    assert "IN SYNC (0 расхождений)" in clean_md
