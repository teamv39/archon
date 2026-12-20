"""Markdown CLI report renderer and offline structural drift computation."""

from __future__ import annotations

from collections import deque
from pathlib import Path
from typing import Any

from archon_ai.contracts import IngestPayload
from archon_ai.extract import extract_directory


def _fmt_list(values: list[str] | None) -> str:
    if not values:
        return "-"
    return ", ".join(f"`{v}`" for v in values)


def render_markdown_report(
    services: list[dict[str, Any]],
    impacts: list[dict[str, Any]],
    findings: list[dict[str, Any]],
) -> str:
    lines: list[str] = [
        "# Archon Impact & Drift Report",
        "",
        f"- **Сервисов:** {len(services)}",
        f"- **Находок дрейфа:** {len(findings)}",
        "",
        "## Blast Radius (find_dependents)",
        "",
        "| Сервис | Зависимый | Путь | Доказательства |",
        "| :--- | :--- | :--- | :--- |",
    ]

    impact_rows = 0
    for impact in impacts:
        product = impact.get("product", "-")
        for dep in impact.get("dependents") or []:
            dep_name = dep.get("product", "-")
            path = " -> ".join(dep.get("path") or [])
            ev = _fmt_list(dep.get("evidence_files") or [])
            lines.append(f"| `{product}` | `{dep_name}` | `{path}` | {ev} |")
            impact_rows += 1

    if impact_rows == 0:
        lines.append("| - | Нет межсервисных зависимостей | - | - |")

    lines.extend(
        [
            "",
            "## Structural Drift",
            "",
            "| Сервис | Серьезность | Находка | Вердикт | Доказательства |",
            "| :--- | :--- | :--- | :--- | :--- |",
        ]
    )

    if not findings:
        lines.append("| - | - | Расхождений не найдено | Документация синхронна | - |")
    else:
        for f in findings:
            service_id = f.get("serviceId", "-")
            severity = f.get("severity", "-")
            title = f.get("title", "-")
            evidence = f.get("evidence") or {}
            verdict = evidence.get("verdict", "-")
            ev_files = f.get("evidence_files") or []
            if not ev_files:
                if evidence.get("docFile"):
                    ev_files = [str(evidence["docFile"])]
                elif evidence.get("codeFile"):
                    loc = str(evidence["codeFile"])
                    if evidence.get("codeLines"):
                        loc = f"{loc}:{evidence['codeLines']}"
                    ev_files = [loc]
            lines.append(
                f"| `{service_id}` | `{severity}` | {title} | {verdict} | {_fmt_list(ev_files)} |"
            )

    lines.append("")
    if findings:
        lines.append(f"**ИТОГ:** DRIFT DETECTED ({len(findings)})")
    else:
        lines.append("**ИТОГ:** IN SYNC (0 расхождений)")
    return "\n".join(lines) + "\n"


def _resolve_offline(payloads: list[IngestPayload]) -> list[dict[str, Any]]:
    """Mirror Model.kt resolve() for offline report generation."""
    by_slug = {p.extraction.product.slug: p for p in payloads}
    edges: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    for payload in payloads:
        src_slug = payload.extraction.product.slug
        container_slugs = {c.slug for c in (payload.extraction.containers or [])}
        for rel in payload.extraction.relationships or []:
            is_local = rel.source == f"product:{src_slug}" or (
                rel.source.startswith("container:")
                and rel.source.split(":", 1)[1] in container_slugs
            )
            if not is_local or rel.direction != "outbound":
                continue
            if rel.target.startswith("container:"):
                continue
            target_slug = rel.target.split(":", 1)[1]
            target = by_slug.get(target_slug)
            if target is None or target_slug == src_slug:
                continue

            label = rel.label.strip()
            matched_key: str | None = None
            if rel.kind == "api_call":
                parts = label.split(None, 1)
                if len(parts) == 2:
                    op_key = f"{parts[0].upper()} {parts[1].rstrip('/') or '/'}"
                    matches = [ep.key for ep in target.endpoints if ep.key == op_key]
                    if len(matches) == 1:
                        matched_key = matches[0]
            elif rel.kind == "event":
                if target.topics.count(label) == 1:
                    matched_key = label

            if matched_key is None:
                continue
            dedupe = (src_slug, target_slug, matched_key)
            if dedupe in seen:
                continue
            seen.add(dedupe)
            edges.append(
                {
                    "source": src_slug,
                    "target": target_slug,
                    "label": matched_key,
                    "kind": rel.kind,
                    "evidence_files": list(rel.evidence_files),
                }
            )
    return edges


def _dependents_offline(root: str, depth: int, edges: list[dict[str, Any]]) -> dict[str, Any]:
    incoming: dict[str, list[dict[str, Any]]] = {}
    for edge in edges:
        incoming.setdefault(edge["target"], []).append(edge)

    seen = {root}
    queue: deque[dict[str, Any]] = deque(
        [{"product": root, "path": [root], "evidence_files": []}]
    )
    dependents: list[dict[str, Any]] = []

    while queue:
        item = queue.popleft()
        if len(item["path"]) > depth:
            continue
        grouped: dict[str, list[str]] = {}
        for edge in incoming.get(item["product"], []):
            grouped.setdefault(edge["source"], []).extend(edge["evidence_files"])
        for caller in sorted(grouped):
            if caller in seen:
                continue
            seen.add(caller)
            ev = list(dict.fromkeys(grouped[caller] + item["evidence_files"]))
            nxt = {"product": caller, "path": [caller] + item["path"], "evidence_files": ev}
            queue.append(nxt)
            dependents.append(nxt)

    return {"product": root, "depth": depth, "dependents": dependents}


def _findings_offline(payload: IngestPayload) -> list[dict[str, Any]]:
    slug = payload.extraction.product.slug
    api = {ep.key: ep for ep in payload.endpoints}
    docs = {m.key: m for m in payload.doc_mentions}
    out: list[dict[str, Any]] = []

    for key in sorted((set(api) - set(docs)) | (set(docs) - set(api))):
        missing_doc = key in api
        op = api[key] if missing_doc else docs[key]
        reason = (
            "Операция есть в OpenAPI, но не упоминается в документации."
            if missing_doc
            else "Документация ссылается на операцию, которой нет в OpenAPI."
        )
        evidence: dict[str, Any] = {"verdict": reason}
        if missing_doc:
            evidence.update(
                {"codeFile": op.file, "codeLines": str(op.line), "codeSnippet": key}
            )
        else:
            evidence.update({"docFile": op.location, "docQuote": key})
        out.append(
            {
                "serviceId": slug,
                "title": f"Не описан {key}" if missing_doc else f"Устаревшая ссылка на {key}",
                "severity": "HIGH",
                "status": "NEW",
                "evidence": evidence,
                "evidence_files": [op.location],
            }
        )
    return out


def build_offline_report(
    demo_dir: Path,
    *,
    service_filter: str | None = None,
    depth: int = 2,
    schema_path: str | Path | None = None,
) -> tuple[str, bool]:
    payloads = extract_directory(demo_dir, schema_path=schema_path)
    edges = _resolve_offline(payloads)
    services = [{"id": p.extraction.product.slug} for p in payloads]

    target_slugs = (
        [service_filter]
        if service_filter
        else [p.extraction.product.slug for p in payloads]
    )
    impacts = [_dependents_offline(slug, depth, edges) for slug in target_slugs]

    findings: list[dict[str, Any]] = []
    for p in payloads:
        if service_filter and p.extraction.product.slug != service_filter:
            continue
        findings.extend(_findings_offline(p))

    markdown = render_markdown_report(services, impacts, findings)
    return markdown, bool(findings)
