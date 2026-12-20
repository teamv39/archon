"""Environment configuration for archon-ai-service."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    core_url: str = "http://127.0.0.1:18080"
    http_timeout: float = 15.0
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8765
    schema_path: str | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            core_url=os.getenv("ARCHON_CORE_URL", "http://127.0.0.1:18080").rstrip("/"),
            http_timeout=float(os.getenv("ARCHON_HTTP_TIMEOUT", "15.0")),
            mcp_host=os.getenv("ARCHON_MCP_HOST", "127.0.0.1"),
            mcp_port=int(os.getenv("ARCHON_MCP_PORT", "8765")),
            schema_path=os.getenv("ARCHON_SCHEMA_PATH") or None,
        )
