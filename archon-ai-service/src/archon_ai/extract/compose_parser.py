"""Line-tracking docker-compose.yml parser for Layer 0 extraction."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml

from archon_ai.contracts import ContainerKind

DB_KEYWORDS = ("postgres", "mysql", "mariadb", "mongo", "cockroach")
CACHE_KEYWORDS = ("redis", "memcached", "valkey")
QUEUE_KEYWORDS = ("kafka", "rabbitmq", "nats", "redpanda", "pulsar")

HOST_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


@dataclass
class ComposeServiceFact:
    name: str
    kind: ContainerKind
    image: str | None
    technology: str | None
    depends_on: list[str] = field(default_factory=list)
    environment: dict[str, str] = field(default_factory=dict)
    evidence_file: str = ""


@dataclass
class ComposeEnvHint:
    source_service: str
    env_key: str
    env_value: str
    target_host: str | None
    evidence_file: str


@dataclass
class ComposeResult:
    services: list[ComposeServiceFact] = field(default_factory=list)
    env_hints: list[ComposeEnvHint] = field(default_factory=list)
    published_topics: list[str] = field(default_factory=list)
    consumed_topics: list[tuple[str, str | None, str]] = field(default_factory=list)  # (topic, producer, ev)


def _slugify(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", raw.lower()).strip("-")
    return slug[:64] or "service"


def _infer_kind(name: str, image: str | None) -> tuple[ContainerKind, str | None]:
    haystack = f"{name} {image or ''}".lower()
    if any(kw in haystack for kw in DB_KEYWORDS):
        tech = "PostgreSQL" if "postgres" in haystack else (image or "Database")
        return "database", tech
    if any(kw in haystack for kw in CACHE_KEYWORDS):
        return "cache", "Redis" if "redis" in haystack else (image or "Cache")
    if any(kw in haystack for kw in QUEUE_KEYWORDS):
        tech = "Kafka" if "kafka" in haystack else (image or "Message Broker")
        return "queue", tech
    return "service", None


def _parse_env(raw_env: Any) -> dict[str, str]:
    if isinstance(raw_env, dict):
        return {str(k): "" if v is None else str(v) for k, v in raw_env.items()}
    if isinstance(raw_env, list):
        out: dict[str, str] = {}
        for item in raw_env:
            if isinstance(item, str) and "=" in item:
                k, v = item.split("=", 1)
                out[k.strip()] = v.strip()
        return out
    return {}


def _parse_depends_on(raw_deps: Any) -> list[str]:
    if isinstance(raw_deps, list):
        return [str(d) for d in raw_deps]
    if isinstance(raw_deps, dict):
        return [str(k) for k in raw_deps.keys()]
    return []


def _extract_host_from_url(value: str) -> str | None:
    cleaned = value.strip()
    if cleaned.startswith("jdbc:"):
        cleaned = cleaned[len("jdbc:") :]
    if "://" in cleaned:
        parsed = urlparse(cleaned)
        if parsed.hostname:
            slug = _slugify(parsed.hostname)
            if HOST_SLUG_RE.match(slug):
                return slug
    return None


def _service_line_ranges(text: str) -> dict[str, tuple[int, int]]:
    """Find 1-based start/end line range for each top-level entry under services:."""
    lines = text.splitlines()
    in_services = False
    services_indent = 0
    service_indent: int | None = None
    starts: list[tuple[str, int]] = []
    last_service_line = len(lines)

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if not in_services:
            if stripped == "services:" or stripped.startswith("services: "):
                in_services = True
                services_indent = indent
            continue

        if indent <= services_indent:
            last_service_line = idx - 1
            break

        if service_indent is None:
            service_indent = indent

        if indent == service_indent and ":" in stripped:
            name = stripped.split(":", 1)[0].strip().strip("\"'")
            starts.append((name, idx))

    ranges: dict[str, tuple[int, int]] = {}
    for pos, (name, start) in enumerate(starts):
        end = starts[pos + 1][1] - 1 if pos + 1 < len(starts) else last_service_line
        while end > start and not lines[end - 1].strip():
            end -= 1
        ranges[name] = (start, end)
    return ranges


def parse_compose(compose_path: Path, rel_path: str) -> ComposeResult:
    text = compose_path.read_text(encoding="utf-8")
    data = yaml.safe_load(text) or {}
    services_map = data.get("services") or {}
    if not isinstance(services_map, dict):
        return ComposeResult()

    ranges = _service_line_ranges(text)
    result = ComposeResult()

    for raw_name, spec in services_map.items():
        if not isinstance(spec, dict):
            continue
        name = _slugify(str(raw_name))
        image = str(spec["image"]) if spec.get("image") else None
        kind, tech = _infer_kind(name, image)
        start, end = ranges.get(str(raw_name), (1, 1))
        evidence = f"{rel_path}:{start}-{end}" if end > start else f"{rel_path}:{start}"
        env = _parse_env(spec.get("environment"))
        deps = [_slugify(d) for d in _parse_depends_on(spec.get("depends_on"))]

        result.services.append(
            ComposeServiceFact(
                name=name,
                kind=kind,
                image=image,
                technology=tech,
                depends_on=deps,
                environment=env,
                evidence_file=evidence,
            )
        )

        producer_hint = env.get("KAFKA_PRODUCER_SERVICE")
        producer_slug = _slugify(producer_hint) if producer_hint else None

        for key, value in env.items():
            upper = key.upper()
            if upper == "KAFKA_PUBLISH_TOPIC" and value.strip():
                result.published_topics.append(value.strip())
            elif upper == "KAFKA_CONSUME_TOPIC" and value.strip():
                result.consumed_topics.append((value.strip(), producer_slug, evidence))
            elif upper.endswith("_URL"):
                host = _extract_host_from_url(value)
                result.env_hints.append(
                    ComposeEnvHint(
                        source_service=name,
                        env_key=key,
                        env_value=value,
                        target_host=host,
                        evidence_file=evidence,
                    )
                )

    return result
