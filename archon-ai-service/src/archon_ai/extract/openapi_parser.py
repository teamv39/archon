"""Line-tracking OpenAPI / Swagger parser for Layer 0 extraction."""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

from archon_ai.contracts import HTTP_METHODS, Operation

YAML_METHOD_RE = re.compile(r"^\s+([a-zA-Z]+):\s*(?:#.*)?$")
YAML_PATH_RE = re.compile(r"^\s+['\"]?(/[^'\":\s]+)['\"]?:\s*(?:#.*)?$")


def _find_yaml_operation_lines(text: str) -> dict[tuple[str, str], int]:
    """Return 1-based line number for each (METHOD, /path) under paths:."""
    lines = text.splitlines()
    in_paths = False
    paths_indent = 0
    current_path: str | None = None
    path_indent: int | None = None
    locations: dict[tuple[str, str], int] = {}

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))

        if not in_paths:
            if stripped == "paths:" or stripped.startswith("paths: "):
                in_paths = True
                paths_indent = indent
            continue

        if indent <= paths_indent:
            break

        if path_indent is None or indent <= path_indent:
            m = YAML_PATH_RE.match(line)
            if m:
                current_path = m.group(1)
                path_indent = indent
            continue

        if current_path and indent > path_indent:
            m = YAML_METHOD_RE.match(line)
            if m:
                method = m.group(1).upper()
                if method in HTTP_METHODS:
                    locations.setdefault((method, current_path), idx)

    return locations


def _find_json_operation_lines(text: str, path: str, method: str) -> int:
    lines = text.splitlines()
    path_line = None
    for idx, line in enumerate(lines, start=1):
        if f'"{path}"' in line:
            path_line = idx
            continue
        if path_line is not None and re.search(rf'"{method.lower()}"\s*:', line, re.IGNORECASE):
            return idx
    return path_line or 1


def parse_openapi(spec_path: Path, rel_path: str) -> list[Operation]:
    text = spec_path.read_text(encoding="utf-8")
    is_json = spec_path.suffix.lower() == ".json"
    spec = json.loads(text) if is_json else (yaml.safe_load(text) or {})
    paths = spec.get("paths") or {}
    if not isinstance(paths, dict):
        return []

    yaml_lines = {} if is_json else _find_yaml_operation_lines(text)
    seen: set[str] = set()
    operations: list[Operation] = []

    for raw_path, methods in paths.items():
        if not isinstance(raw_path, str) or not isinstance(methods, dict):
            continue
        for raw_method in methods.keys():
            if not isinstance(raw_method, str):
                continue
            method = raw_method.upper()
            if method not in HTTP_METHODS:
                continue
            if is_json:
                line = _find_json_operation_lines(text, raw_path, method)
            else:
                line = yaml_lines.get((method, raw_path), 1)
            op = Operation(method=method, path=raw_path, file=rel_path, line=line)
            if op.key not in seen:
                seen.add(op.key)
                operations.append(op)

    return operations
