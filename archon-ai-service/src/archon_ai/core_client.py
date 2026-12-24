"""Thin HTTP client for archon-core-service (no direct PostgreSQL/AGE access per ADR-0010)."""

from __future__ import annotations

from typing import Any

import httpx

from archon_ai.contracts import IngestPayload


class CoreApiError(RuntimeError):
    """Base error for archon-core-service HTTP interactions."""


class CoreUnavailableError(CoreApiError):
    """Raised when archon-core-service cannot be reached."""


class CoreNotFoundError(CoreApiError):
    """Raised when the requested resource does not exist (HTTP 404)."""


class CoreValidationError(CoreApiError):
    """Raised when archon-core-service rejects the request (HTTP 400)."""


class CoreHttpClient:
    def __init__(
        self,
        base_url: str = "http://127.0.0.1:18080",
        timeout: float = 15.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(
            base_url=self.base_url,
            timeout=timeout,
            transport=transport,
            headers={"Accept": "application/json", "User-Agent": "archon-ai-service"},
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "CoreHttpClient":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        try:
            response = self._client.request(method, path, params=params, json=json_body)
        except httpx.RequestError as exc:
            raise CoreUnavailableError(
                f"Cannot reach archon-core-service at {self.base_url}: {exc}"
            ) from exc

        if response.status_code == 404:
            raise CoreNotFoundError(f"Resource not found: {method} {path}")
        if response.status_code == 400:
            raise CoreValidationError(
                f"Bad request for {method} {path}: {response.text.strip() or 'HTTP 400'}"
            )
        if response.status_code >= 400:
            raise CoreApiError(
                f"Upstream error HTTP {response.status_code} for {method} {path}: "
                f"{response.text.strip()}"
            )
        return response.json()

    def health(self) -> dict[str, Any]:
        return self._request("GET", "/health")

    def ingest(self, payload: IngestPayload | dict[str, Any]) -> dict[str, Any]:
        body = payload.to_wire_dict() if isinstance(payload, IngestPayload) else payload
        return self._request("POST", "/api/v1/ingest", json_body=body)

    def get_services(self) -> list[dict[str, Any]]:
        return self._request("GET", "/api/v1/services")

    def get_service(self, service_id: str) -> dict[str, Any]:
        return self._request("GET", f"/api/v1/services/{service_id}")

    def get_findings(
        self,
        *,
        service_id: str | None = None,
        status: str | None = None,
        severity: str | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {}
        if service_id:
            params["serviceId"] = service_id
        if status:
            params["status"] = status
        if severity:
            params["severity"] = severity
        return self._request("GET", "/api/v1/findings", params=params or None)

    def get_impact(self, product: str, depth: int = 2) -> dict[str, Any]:
        if not 1 <= depth <= 5:
            raise CoreValidationError(f"depth must be in 1..5, got {depth}")
        return self._request(
            "GET",
            "/api/v1/impact",
            params={"product": product, "depth": depth},
        )

    def get_diagram(self, level: str = "container") -> dict[str, Any]:
        return self._request("GET", "/api/v1/diagrams/c4", params={"level": level})
