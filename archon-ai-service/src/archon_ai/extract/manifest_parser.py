"""Native manifest parsers (no tree-sitter) for Layer 0 extraction."""

from __future__ import annotations

import json
import re
import tomllib
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class ManifestInfo:
    primary_language: str | None = None
    technologies: list[str] = field(default_factory=list)
    evidence_files: list[str] = field(default_factory=list)


def _add_unique(items: list[str], value: str) -> None:
    if value and value not in items:
        items.append(value)


def parse_manifests(manifest_paths: list[Path], repo_root: Path, prefix: str) -> ManifestInfo:
    info = ManifestInfo()

    for path in manifest_paths:
        rel = f"{prefix}/{path.relative_to(repo_root).as_posix()}"
        name = path.name
        text = path.read_text(encoding="utf-8", errors="ignore")

        if name in {"build.gradle.kts", "build.gradle"}:
            info.evidence_files.append(rel)
            if "kotlin" in text.lower():
                info.primary_language = info.primary_language or "kotlin"
                _add_unique(info.technologies, "Kotlin")
            else:
                info.primary_language = info.primary_language or "java"
                _add_unique(info.technologies, "Java")
            if "spring-boot" in text.lower() or "springframework.boot" in text.lower():
                _add_unique(info.technologies, "Spring Boot 3" if "3." in text else "Spring Boot")
            if "postgresql" in text.lower():
                _add_unique(info.technologies, "PostgreSQL")
            if "kafka" in text.lower():
                _add_unique(info.technologies, "Kafka")

        elif name == "pom.xml":
            info.evidence_files.append(rel)
            info.primary_language = info.primary_language or "java"
            _add_unique(info.technologies, "Java")
            try:
                root = ET.fromstring(text)
                artifacts = [
                    elem.text.lower()
                    for elem in root.iter()
                    if elem.tag.endswith("artifactId") and elem.text
                ]
            except ET.ParseError:
                artifacts = re.findall(r"<artifactId>([^<]+)</artifactId>", text)
                artifacts = [a.lower() for a in artifacts]
            joined = " ".join(artifacts)
            if "spring-boot" in joined:
                _add_unique(info.technologies, "Spring Boot 3" if "3." in text else "Spring Boot")
            if "kafka" in joined:
                _add_unique(info.technologies, "Kafka")
            if "postgresql" in joined:
                _add_unique(info.technologies, "PostgreSQL")

        elif name == "pyproject.toml":
            info.evidence_files.append(rel)
            info.primary_language = info.primary_language or "python"
            _add_unique(info.technologies, "Python")
            try:
                data = tomllib.loads(text)
                deps = " ".join(str(d).lower() for d in data.get("project", {}).get("dependencies", []))
            except tomllib.TOMLDecodeError:
                deps = text.lower()
            if "fastapi" in deps:
                _add_unique(info.technologies, "FastAPI")
            if "kafka" in deps:
                _add_unique(info.technologies, "Kafka")
            if "httpx" in deps:
                _add_unique(info.technologies, "httpx")
            if "psycopg" in deps or "asyncpg" in deps:
                _add_unique(info.technologies, "PostgreSQL")

        elif name == "requirements.txt":
            info.evidence_files.append(rel)
            info.primary_language = info.primary_language or "python"
            _add_unique(info.technologies, "Python")
            low = text.lower()
            if "fastapi" in low:
                _add_unique(info.technologies, "FastAPI")
            if "kafka" in low:
                _add_unique(info.technologies, "Kafka")

        elif name == "package.json":
            info.evidence_files.append(rel)
            try:
                pkg = json.loads(text)
            except json.JSONDecodeError:
                pkg = {}
            deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
            keys = " ".join(deps.keys()).lower()
            info.primary_language = info.primary_language or (
                "typescript" if "typescript" in keys else "javascript"
            )
            if "@nestjs" in keys:
                _add_unique(info.technologies, "NestJS")
            if "express" in keys:
                _add_unique(info.technologies, "Express")

        elif name == "go.mod":
            info.evidence_files.append(rel)
            info.primary_language = info.primary_language or "go"
            _add_unique(info.technologies, "Go")
            if "chi" in text.lower():
                _add_unique(info.technologies, "Chi")
            if "gin-gonic" in text.lower():
                _add_unique(info.technologies, "Gin")

    return info
