"""Deterministic regex scanner over source code and application*.yml configs."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

CALL_COMMENT_RE = re.compile(
    r"(?:Call|Calls|HTTP)\s+([a-z0-9][a-z0-9-]*-service)\s*:\s*"
    r"(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS|TRACE)\s+(/[a-zA-Z0-9_/{}:.-]+)",
    re.IGNORECASE,
)
JDBC_URL_RE = re.compile(r"jdbc:[a-z0-9]+://([a-z0-9][a-z0-9-]*)(?::\d+)?(?:/[^\s\"']*)?", re.IGNORECASE)
SERVICE_URL_RE = re.compile(r"https?://([a-z0-9][a-z0-9-]*-service)(?::\d+)?", re.IGNORECASE)
PUBLISH_YAML_RE = re.compile(r"publish\s*:\s*['\"]?([a-zA-Z0-9._-]+)['\"]?", re.IGNORECASE)
PUBLISH_CONST_RE = re.compile(r"PUBLISH_TOPIC\s*=\s*['\"]([a-zA-Z0-9._-]+)['\"]", re.IGNORECASE)
CONSUME_CONST_RE = re.compile(
    r"CONSUME_TOPIC\s*=\s*['\"]([a-zA-Z0-9._-]+)['\"](?:.*from\s+([a-z0-9][a-z0-9-]*-service))?",
    re.IGNORECASE,
)


@dataclass
class HttpCallFact:
    target_slug: str
    method: str
    path: str
    evidence_file: str

    @property
    def label(self) -> str:
        clean_path = self.path.rstrip("/") or "/"
        return f"{self.method.upper()} {clean_path}"


@dataclass
class DbAccessFact:
    target_slug: str
    evidence_file: str


@dataclass
class TopicConsumeFact:
    topic: str
    producer_slug: str | None
    evidence_file: str


@dataclass
class CodeScanResult:
    http_calls: list[HttpCallFact] = field(default_factory=list)
    db_accesses: list[DbAccessFact] = field(default_factory=list)
    service_url_refs: list[tuple[str, str]] = field(default_factory=list)  # (slug, ev)
    published_topics: list[str] = field(default_factory=list)
    consumed_topics: list[TopicConsumeFact] = field(default_factory=list)


def scan_sources_and_configs(
    files: list[Path],
    repo_root: Path,
    prefix: str,
    own_slug: str,
) -> CodeScanResult:
    result = CodeScanResult()

    for path in files:
        rel = f"{prefix}/{path.relative_to(repo_root).as_posix()}"
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        for idx, line in enumerate(lines, start=1):
            ev = f"{rel}:{idx}"

            for m in CALL_COMMENT_RE.finditer(line):
                target = m.group(1).lower()
                if target != own_slug:
                    result.http_calls.append(
                        HttpCallFact(
                            target_slug=target,
                            method=m.group(2).upper(),
                            path=m.group(3).rstrip(".,;:)`\"'"),
                            evidence_file=ev,
                        )
                    )

            for m in JDBC_URL_RE.finditer(line):
                host = m.group(1).lower()
                result.db_accesses.append(DbAccessFact(target_slug=host, evidence_file=ev))

            for m in SERVICE_URL_RE.finditer(line):
                target = m.group(1).lower()
                if target != own_slug:
                    result.service_url_refs.append((target, ev))

            for m in PUBLISH_YAML_RE.finditer(line):
                topic = m.group(1).strip()
                if topic and topic not in result.published_topics:
                    result.published_topics.append(topic)

            for m in PUBLISH_CONST_RE.finditer(line):
                topic = m.group(1).strip()
                if topic and topic not in result.published_topics:
                    result.published_topics.append(topic)

            for m in CONSUME_CONST_RE.finditer(line):
                topic = m.group(1).strip()
                producer = m.group(2).lower() if m.group(2) else None
                result.consumed_topics.append(
                    TopicConsumeFact(topic=topic, producer_slug=producer, evidence_file=ev)
                )

    return result
