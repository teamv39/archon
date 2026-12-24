"""Builder assembling validated IngestPayload (Extraction Contract v1.0 + defense envelope)."""

from __future__ import annotations

import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from archon_ai.contracts import (
    Container,
    ExternalSystem,
    ExtractionContract,
    IngestPayload,
    Operation,
    Product,
    Relationship,
    Repository,
    validate_extraction_schema,
)
from archon_ai.extract.code_scanner import scan_sources_and_configs
from archon_ai.extract.compose_parser import parse_compose
from archon_ai.extract.discovery import discover_files
from archon_ai.extract.docs_parser import parse_doc_mentions, parse_readme
from archon_ai.extract.manifest_parser import parse_manifests
from archon_ai.extract.openapi_parser import parse_openapi

DEFAULT_COMMIT_SHA = "0000000"
DEFAULT_BRANCH = "main"


def _slugify(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", raw.lower()).strip("-")
    return slug[:64] or "service"


def _git_meta(repo_path: Path, slug: str) -> tuple[str, str, str]:
    """Return (url, commit_sha, default_branch) with deterministic fallback."""
    url = f"https://github.com/teamv39/{slug}"
    commit_sha = DEFAULT_COMMIT_SHA
    branch = DEFAULT_BRANCH

    def _run(args: list[str]) -> str | None:
        try:
            proc = subprocess.run(
                args,
                cwd=repo_path,
                check=True,
                capture_output=True,
                text=True,
                timeout=3,
            )
            return proc.stdout.strip() or None
        except (OSError, subprocess.SubprocessError):
            return None

    detected_sha = _run(["git", "rev-parse", "--short=7", "HEAD"])
    if detected_sha and re.fullmatch(r"[a-f0-9]{7,40}", detected_sha):
        commit_sha = detected_sha

    detected_url = _run(["git", "remote", "get-url", "origin"])
    if detected_url and detected_url.startswith(("http://", "https://")):
        url = detected_url

    detected_branch = _run(["git", "rev-parse", "--abbrev-ref", "HEAD"])
    if detected_branch and detected_branch != "HEAD":
        branch = detected_branch

    return url, commit_sha, branch


def _dedupe_evidence(items: list[str]) -> list[str]:
    out: list[str] = []
    for item in items:
        if item and item not in out:
            out.append(item)
    return out


def extract_service(
    repo_path: Path,
    service_prefix: str | None = None,
    schema_path: str | Path | None = None,
    scanned_at: datetime | None = None,
) -> IngestPayload:
    root = repo_path.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Service directory not found: {root}")

    slug = _slugify(root.name)
    prefix = service_prefix or slug
    files = discover_files(root)

    readme_rel = f"{prefix}/{files.readme.relative_to(root).as_posix()}" if files.readme else None
    readme_meta = parse_readme(files.readme, readme_rel)
    manifest_info = parse_manifests(files.manifests, root, prefix)

    # OpenAPI endpoints (deduplicated by Operation.key)
    endpoints: list[Operation] = []
    seen_ep_keys: set[str] = set()
    for oa_path in files.openapi:
        rel = f"{prefix}/{oa_path.relative_to(root).as_posix()}"
        for op in parse_openapi(oa_path, rel):
            if op.key not in seen_ep_keys:
                seen_ep_keys.add(op.key)
                endpoints.append(op)

    # Markdown endpoint mentions
    doc_mentions = parse_doc_mentions(files.docs, root, prefix)

    # Compose parsing
    containers_by_slug: dict[str, Container] = {}
    external_by_slug: dict[str, ExternalSystem] = {}
    relationships: list[Relationship] = []
    rel_keys: set[tuple[str, str, str, str]] = set()
    topics: list[str] = []

    def _add_topic(topic: str) -> None:
        if topic and topic not in topics:
            topics.append(topic)

    def _add_external(ext_slug: str, evidence: str, name: str | None = None) -> None:
        if ext_slug == slug or ext_slug in containers_by_slug:
            return
        existing = external_by_slug.get(ext_slug)
        if existing:
            if evidence not in existing.evidence_files:
                existing.evidence_files.append(evidence)
            return
        external_by_slug[ext_slug] = ExternalSystem(
            slug=ext_slug,
            name=name or ext_slug,
            scope="internal",
            evidence_files=[evidence],
        )

    def _add_relationship(rel: Relationship) -> None:
        dedupe_key = (rel.source, rel.target, rel.kind, rel.label)
        if dedupe_key in rel_keys:
            return
        rel_keys.add(dedupe_key)
        relationships.append(rel)

    compose_deps: list[tuple[str, str, str]] = []
    compose_env_hints = []
    compose_consumed: list[tuple[str, str | None, str]] = []

    tech_label = " / ".join(manifest_info.technologies) if manifest_info.technologies else None
    for compose_path in files.compose:
        rel = f"{prefix}/{compose_path.relative_to(root).as_posix()}"
        parsed = parse_compose(compose_path, rel)
        for svc in parsed.services:
            if svc.name not in containers_by_slug:
                containers_by_slug[svc.name] = Container(
                    slug=svc.name,
                    name=svc.name,
                    kind=svc.kind,
                    technology=(svc.technology or tech_label) if svc.kind == "service" else svc.technology,
                    evidence_files=[svc.evidence_file],
                )
            for dep in svc.depends_on:
                compose_deps.append((svc.name, dep, svc.evidence_file))
        compose_env_hints.extend(parsed.env_hints)
        for topic in parsed.published_topics:
            _add_topic(topic)
        compose_consumed.extend(parsed.consumed_topics)

    # Ensure primary service container exists for relationship source
    primary_container_slug = next(
        (c.slug for c in containers_by_slug.values() if c.kind == "service"),
        None,
    )
    if primary_container_slug is None:
        primary_ev = (
            endpoints[0].location
            if endpoints
            else (manifest_info.evidence_files[0] if manifest_info.evidence_files else (readme_rel or f"{prefix}/README.md"))
        )
        primary_container_slug = slug
        containers_by_slug[slug] = Container(
            slug=slug,
            name=readme_meta.name or slug,
            kind="service",
            technology=tech_label,
            evidence_files=[primary_ev],
        )

    primary_source_ref = f"container:{primary_container_slug}"

    # Internal depends_on edges from docker-compose
    for src, dst, ev in compose_deps:
        dst_container = containers_by_slug.get(dst)
        if dst_container is None:
            continue
        dep_kind = "data" if dst_container.kind in {"database", "cache"} else (
            "event" if dst_container.kind == "queue" else "sync"
        )
        _add_relationship(
            Relationship(
                source=f"container:{src}",
                target=f"container:{dst}",
                label=f"depends_on {dst}",
                kind=dep_kind,
                technology=dst_container.technology,
                evidence_files=[ev],
            )
        )

    # Scan source code & application*.yml
    scan = scan_sources_and_configs(files.configs + files.sources, root, prefix, slug)
    for topic in scan.published_topics:
        _add_topic(topic)

    # HTTP calls -> exact METHOD /path matching for Kotlin resolve()
    for call in scan.http_calls:
        _add_external(call.target_slug, call.evidence_file)
        _add_relationship(
            Relationship(
                source=primary_source_ref,
                target=f"external:{call.target_slug}",
                label=call.label,
                kind="api_call",
                technology="HTTP",
                evidence_files=[call.evidence_file],
            )
        )

    # Direct DB accesses (e.g. auth-db shared DB defect)
    for db in scan.db_accesses:
        if db.target_slug in containers_by_slug:
            continue
        _add_external(db.target_slug, db.evidence_file)
        _add_relationship(
            Relationship(
                source=primary_source_ref,
                target=f"external:{db.target_slug}",
                label="direct-db-access",
                kind="data",
                technology="PostgreSQL",
                evidence_files=[db.evidence_file],
            )
        )

    # Env URL references to external DBs not yet seen
    for hint in compose_env_hints:
        if not hint.target_host or hint.target_host == slug or hint.target_host in containers_by_slug:
            continue
        if "DB" in hint.env_key.upper() or hint.target_host.endswith("-db"):
            _add_external(hint.target_host, hint.evidence_file)
            _add_relationship(
                Relationship(
                    source=f"container:{hint.source_service}",
                    target=f"external:{hint.target_host}",
                    label="direct-db-access",
                    kind="data",
                    technology="PostgreSQL",
                    evidence_files=[hint.evidence_file],
                )
            )
        else:
            _add_external(hint.target_host, hint.evidence_file)

    # External topic consumptions -> exact topic label matching for Kotlin resolve()
    compose_producer_by_topic: dict[str, str] = {}
    for topic, producer, _ in compose_consumed:
        if producer:
            compose_producer_by_topic[topic] = producer

    for topic, producer, ev in compose_consumed:
        if producer and producer != slug:
            _add_external(producer, ev)
            _add_relationship(
                Relationship(
                    source=primary_source_ref,
                    target=f"external:{producer}",
                    label=topic,
                    kind="event",
                    technology="Kafka",
                    evidence_files=[ev],
                )
            )

    for consumed in scan.consumed_topics:
        producer = consumed.producer_slug or compose_producer_by_topic.get(consumed.topic)
        if producer and producer != slug:
            _add_external(producer, consumed.evidence_file)
            _add_relationship(
                Relationship(
                    source=primary_source_ref,
                    target=f"external:{producer}",
                    label=consumed.topic,
                    kind="event",
                    technology="Kafka",
                    evidence_files=[consumed.evidence_file],
                )
            )

    # Ensure product evidence_files is non-empty
    product_evidence = _dedupe_evidence(
        ([readme_rel] if readme_rel else [])
        + ([endpoints[0].location] if endpoints else [])
        + manifest_info.evidence_files
        + ([c.evidence_files[0] for c in containers_by_slug.values()][:1])
    )
    if not product_evidence:
        product_evidence = [f"{prefix}/README.md"]

    repo_url, commit_sha, default_branch = _git_meta(root, slug)
    ts = scanned_at or datetime.now(timezone.utc).replace(microsecond=0)

    extraction = ExtractionContract(
        repository=Repository(
            url=repo_url,
            commit_sha=commit_sha,
            default_branch=default_branch,
            primary_language=manifest_info.primary_language,
            scanned_at=ts,
        ),
        product=Product(
            slug=slug,
            name=readme_meta.name or slug,
            team_slug=readme_meta.team_slug,
            team_name=readme_meta.team_name,
            business_description=readme_meta.business_description,
            tech_description=tech_label,
            evidence_files=product_evidence,
        ),
        containers=list(containers_by_slug.values()) or None,
        external_systems=list(external_by_slug.values()) or None,
        relationships=relationships or None,
    )

    payload = IngestPayload(
        extraction=extraction,
        endpoints=endpoints,
        doc_mentions=doc_mentions,
        topics=topics,
    )
    validate_extraction_schema(payload.to_extraction_dict(), schema_path=schema_path)
    return payload


def extract_directory(
    root_dir: Path,
    schema_path: str | Path | None = None,
) -> list[IngestPayload]:
    root = root_dir.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Directory not found: {root}")
    subdirs = sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("."))
    if not subdirs:
        raise ValueError(f"No service subdirectories found in {root}")
    return [extract_service(d, schema_path=schema_path) for d in subdirs]
