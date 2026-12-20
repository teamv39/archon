"""Two-pass file discovery with ignore list (RFC Hybrid Analysis Pipeline)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

IGNORED_DIRS = frozenset(
    {".git", "node_modules", "build", "target", "dist", ".venv", "venv", "__pycache__"}
)

COMPOSE_NAMES = frozenset({"docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"})
OPENAPI_NAMES = frozenset(
    {"openapi.yaml", "openapi.yml", "openapi.json", "swagger.yaml", "swagger.json"}
)
MANIFEST_NAMES = frozenset(
    {
        "build.gradle.kts",
        "build.gradle",
        "pom.xml",
        "pyproject.toml",
        "requirements.txt",
        "package.json",
        "go.mod",
    }
)
SOURCE_SUFFIXES = frozenset({".kt", ".java", ".py", ".ts", ".js", ".go"})


@dataclass
class DiscoveredFiles:
    compose: list[Path] = field(default_factory=list)
    openapi: list[Path] = field(default_factory=list)
    manifests: list[Path] = field(default_factory=list)
    configs: list[Path] = field(default_factory=list)
    docs: list[Path] = field(default_factory=list)
    readme: Path | None = None
    sources: list[Path] = field(default_factory=list)


def discover_files(repo_root: Path) -> DiscoveredFiles:
    result = DiscoveredFiles()
    for path in sorted(repo_root.rglob("*")):
        rel = path.relative_to(repo_root)
        if any(part in IGNORED_DIRS for part in rel.parts):
            continue
        if not path.is_file():
            continue

        name = path.name
        lower = name.lower()
        if name in COMPOSE_NAMES:
            result.compose.append(path)
        elif name in OPENAPI_NAMES:
            result.openapi.append(path)
        elif name in MANIFEST_NAMES:
            result.manifests.append(path)
        elif lower == "readme.md" and len(rel.parts) == 1:
            result.readme = path
        elif path.suffix.lower() == ".md" and "docs" in rel.parts:
            result.docs.append(path)
        elif (
            name == ".env.example"
            or (name.startswith("application") and path.suffix.lower() in {".yml", ".yaml"})
        ):
            result.configs.append(path)
        elif path.suffix.lower() in SOURCE_SUFFIXES:
            result.sources.append(path)

    return result
