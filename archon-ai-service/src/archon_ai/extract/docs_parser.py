"""Markdown documentation parser for README metadata and endpoint mentions."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from archon_ai.contracts import Operation

ENDPOINT_MENTION_RE = re.compile(
    r"\b(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS|TRACE)\s+(/[a-zA-Z0-9_/{}:.-]+)"
)
TEAM_LINE_RE = re.compile(
    r"^(?:Team|Команда)\s*:\s*([^(\n]+?)(?:\s*\(([a-z0-9][a-z0-9-]{0,63})\))?\s*$",
    re.IGNORECASE,
)


@dataclass
class ReadmeMeta:
    name: str | None = None
    team_name: str = "Team V39"
    team_slug: str = "v39"
    business_description: str | None = None
    evidence_file: str | None = None


def _slugify(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", raw.lower()).strip("-")
    return slug[:64] or "team"


def parse_readme(readme_path: Path | None, rel_path: str | None) -> ReadmeMeta:
    if readme_path is None or not readme_path.is_file():
        return ReadmeMeta()

    meta = ReadmeMeta(evidence_file=rel_path)
    lines = readme_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("# ") and meta.name is None:
            meta.name = stripped[2:].strip()
            continue
        team_match = TEAM_LINE_RE.match(stripped)
        if team_match:
            meta.team_name = team_match.group(1).strip()
            meta.team_slug = team_match.group(2) or _slugify(meta.team_name)
            continue
        if not stripped.startswith("#") and meta.business_description is None:
            meta.business_description = stripped
    return meta


def parse_doc_mentions(doc_paths: list[Path], repo_root: Path, prefix: str) -> list[Operation]:
    seen: set[str] = set()
    mentions: list[Operation] = []

    for doc_path in doc_paths:
        rel = f"{prefix}/{doc_path.relative_to(repo_root).as_posix()}"
        lines = doc_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        for idx, line in enumerate(lines, start=1):
            for match in ENDPOINT_MENTION_RE.finditer(line):
                method = match.group(1).upper()
                path = match.group(2).rstrip(".,;:)``\"'")
                if not path.startswith("/"):
                    continue
                op = Operation(method=method, path=path, file=rel, line=idx)
                if op.key not in seen:
                    seen.add(op.key)
                    mentions.append(op)

    return mentions
