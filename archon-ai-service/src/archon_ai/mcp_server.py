"""Thin FastMCP server backed solely by archon-core-service HTTP API (ADR-0010)."""

from __future__ import annotations

import json
from typing import Any

from fastmcp import FastMCP

from archon_ai.config import Settings
from archon_ai.core_client import CoreApiError, CoreHttpClient


def _dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def _error(exc: Exception) -> str:
    return _dumps({"error": type(exc).__name__, "message": str(exc)})


def create_mcp_server(client: CoreHttpClient | None = None) -> FastMCP:
    settings = Settings.from_env()
    core = client or CoreHttpClient(base_url=settings.core_url, timeout=settings.http_timeout)
    mcp = FastMCP("Archon Context Server")

    @mcp.tool()
    def find_dependents(product: str, depth: int = 2) -> str:
        """Find services that depend on `product` (reverse blast radius) with evidence_files.

        Args:
            product: Service/product slug (e.g. "billing-service").
            depth: Traversal depth from 1 to 5 (default 2).
        """
        try:
            return _dumps(core.get_impact(product=product, depth=depth))
        except CoreApiError as exc:
            return _error(exc)

    @mcp.tool()
    def check_drift(
        service_id: str | None = None,
        severity: str | None = None,
        status: str | None = None,
    ) -> str:
        """Check structural documentation drift findings from archon-core-service.

        Args:
            service_id: Optional service slug filter.
            severity: Optional severity filter (CRITICAL, HIGH, MEDIUM, LOW).
            status: Optional status filter (NEW, CONFIRMED, RISK_ACCEPTED, FALSE_POSITIVE).
        """
        try:
            findings = core.get_findings(
                service_id=service_id,
                severity=severity,
                status=status,
            )
            return _dumps(
                {
                    "count": len(findings),
                    "has_drift": bool(findings),
                    "findings": findings,
                }
            )
        except CoreApiError as exc:
            return _error(exc)

    @mcp.tool()
    def get_service_contract(service_id: str, endpoint: str | None = None) -> str:
        """Get service passport, endpoints, outgoing calls, and contracts.

        Args:
            service_id: Service slug (e.g. "billing-service").
            endpoint: Optional path filter (e.g. "/api/v1/invoices").
        """
        try:
            service = core.get_service(service_id)
        except CoreApiError as exc:
            return _error(exc)

        if endpoint:
            normalized = endpoint.rstrip("/") or "/"
            contracts = service.get("contracts") or []
            matched = [
                c
                for c in contracts
                if str(c.get("endpoint", "")).rstrip("/") == normalized
                or normalized in str(c.get("endpoint", ""))
            ]
            return _dumps(
                {
                    "service": service_id,
                    "endpoint": endpoint,
                    "driftStatus": service.get("driftStatus"),
                    "contracts": matched,
                }
            )
        return _dumps(service)

    @mcp.tool()
    def list_services() -> str:
        """List all services registered in archon-core-service."""
        try:
            services = core.get_services()
            return _dumps({"count": len(services), "services": services})
        except CoreApiError as exc:
            return _error(exc)

    @mcp.resource("archon://services")
    def services_resource() -> str:
        """Catalog of all services in the current tenant graph."""
        try:
            return _dumps(core.get_services())
        except CoreApiError as exc:
            return _error(exc)

    @mcp.resource("archon://services/{service_id}/overview")
    def service_overview_resource(service_id: str) -> str:
        """Passport and dependencies of a single service."""
        try:
            return _dumps(core.get_service(service_id))
        except CoreApiError as exc:
            return _error(exc)

    @mcp.resource("archon://findings/{service_id}")
    def service_findings_resource(service_id: str) -> str:
        """Drift findings for a single service."""
        try:
            return _dumps(core.get_findings(service_id=service_id))
        except CoreApiError as exc:
            return _error(exc)

    return mcp
