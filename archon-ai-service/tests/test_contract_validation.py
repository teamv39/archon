"""Parameterized Extraction Contract v1.0 validation tests (ARCH-54)."""

from __future__ import annotations

import copy
import importlib.util
import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from archon_ai.contracts import ExtractionContract, SchemaValidationError, validate_extraction_schema
from archon_ai.extract import extract_directory

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACT_DIR = REPO_ROOT / "docs" / "architecture" / "contracts"
SCHEMA_PATH = CONTRACT_DIR / "extraction-v1.json"
FIXTURE_PATH = CONTRACT_DIR / "fixtures" / "sample-ecommerce.json"
VALIDATE_SCRIPT = CONTRACT_DIR / "validate_contract.py"
DEMO_REPOS = REPO_ROOT / "demo-repos"


def _load_fixture() -> dict[str, Any]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def _load_defense_examples() -> list[dict[str, Any]]:
    spec = importlib.util.spec_from_file_location("defense_check", REPO_ROOT / "defense" / "check.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.examples()


def _run_validate_script(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, str(VALIDATE_SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )


def test_schema_matches_draft_2020_12_metaschema() -> None:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)


def test_golden_fixture_passes_schema_roundtrip_and_cli() -> None:
    fixture = _load_fixture()
    validate_extraction_schema(fixture)

    contract = ExtractionContract.model_validate(fixture)
    round_tripped = json.loads(contract.model_dump_json(by_alias=True, exclude_none=True))
    validate_extraction_schema(round_tripped)

    cli_default = _run_validate_script()
    assert cli_default.returncode == 0, cli_default.stdout + cli_default.stderr
    assert "PASS" in cli_default.stdout

    cli_file = _run_validate_script(str(FIXTURE_PATH))
    assert cli_file.returncode == 0, cli_file.stdout + cli_file.stderr
    assert "PASS" in cli_file.stdout


def test_demo_repos_extracted_payloads_pass_contract_and_cli(tmp_path: Path) -> None:
    payloads = extract_directory(DEMO_REPOS)
    by_slug = {p.extraction.product.slug: p for p in payloads}
    assert set(by_slug.keys()) == {"billing-service", "notification-service", "order-service"}

    for slug, payload in by_slug.items():
        wire = payload.to_wire_dict()
        validate_extraction_schema(wire["extraction"])

        payload_file = tmp_path / f"{slug}.json"
        payload_file.write_text(json.dumps(wire, ensure_ascii=False, indent=2), encoding="utf-8")
        res = _run_validate_script(str(payload_file))
        assert res.returncode == 0, f"{slug} failed: {res.stdout}\n{res.stderr}"
        assert "IngestPayload" in res.stdout
        assert "PASS" in res.stdout


def test_defense_synthetic_examples_pass_schema() -> None:
    examples = _load_defense_examples()
    assert len(examples) == 3
    for item in examples:
        validate_extraction_schema(item["extraction"])


NEGATIVE_CASES: list[tuple[str, Callable[[dict[str, Any]], None], bool]] = [
    # Missing required fields
    ("missing $schema_version", lambda d: d.pop("$schema_version"), False),
    ("missing repository", lambda d: d.pop("repository"), True),
    ("missing product", lambda d: d.pop("product"), True),
    ("missing repository.commit_sha", lambda d: d["repository"].pop("commit_sha"), True),
    ("missing product.slug", lambda d: d["product"].pop("slug"), True),
    ("missing product.evidence_files", lambda d: d["product"].pop("evidence_files"), True),
    # Empty evidence_files (Zero Drift invariant)
    ("empty evidence_files on product", lambda d: d["product"].__setitem__("evidence_files", []), True),
    ("empty evidence_files on container", lambda d: d["containers"][0].__setitem__("evidence_files", []), True),
    (
        "empty evidence_files on external_system",
        lambda d: d["external_systems"][0].__setitem__("evidence_files", []),
        True,
    ),
    (
        "empty evidence_files on relationship",
        lambda d: d["relationships"][0].__setitem__("evidence_files", []),
        True,
    ),
    ("empty evidence_files on flow", lambda d: d["flows"][0].__setitem__("evidence_files", []), True),
    # Invalid $schema_version
    ("schema_version 0.9", lambda d: d.__setitem__("$schema_version", "0.9"), False),
    ("schema_version 2.0", lambda d: d.__setitem__("$schema_version", "2.0"), False),
    ("schema_version v1.0", lambda d: d.__setitem__("$schema_version", "v1.0"), True),
    ("schema_version 1", lambda d: d.__setitem__("$schema_version", "1"), True),
    # Invalid formats
    ("invalid commit_sha", lambda d: d["repository"].__setitem__("commit_sha", "not-a-sha"), True),
    ("invalid slug Order_API", lambda d: d["containers"][0].__setitem__("slug", "Order_API"), True),
    ("invalid scanned_at", lambda d: d["repository"].__setitem__("scanned_at", "not-a-date"), True),
    # Invalid relationships & references
    (
        "EntityRef component from v1.1",
        lambda d: d["relationships"][0].__setitem__("source", "component:a.b"),
        True,
    ),
    (
        "EntityRef invalid prefix",
        lambda d: d["relationships"][0].__setitem__("target", "invalid:billing"),
        True,
    ),
    ("invalid relationship kind grpc", lambda d: d["relationships"][0].__setitem__("kind", "grpc"), True),
    ("confidence above 1.0", lambda d: d["relationships"][0].__setitem__("confidence", 1.5), True),
    ("confidence below 0.0", lambda d: d["relationships"][0].__setitem__("confidence", -0.1), True),
    # Structural violations
    (
        "unknown field k8s_hints on container",
        lambda d: d["containers"][0].__setitem__("k8s_hints", {"ns": "default"}),
        True,
    ),
    ("unknown top-level field", lambda d: d.__setitem__("unexpected_field", "value"), True),
    ("flow with empty steps", lambda d: d["flows"][0].__setitem__("steps", []), True),
    (
        "uncertainty field not dot-path",
        lambda d: d["uncertainties"][0].__setitem__("field", "$.product.team_name"),
        True,
    ),
]


@pytest.mark.parametrize(
    ("case_name", "mutate", "check_pydantic"),
    NEGATIVE_CASES,
    ids=[case[0] for case in NEGATIVE_CASES],
)
def test_invalid_contract_raises_schema_validation_error(
    case_name: str,
    mutate: Callable[[dict[str, Any]], None],
    check_pydantic: bool,
) -> None:
    doc = copy.deepcopy(_load_fixture())
    mutate(doc)

    with pytest.raises(SchemaValidationError) as exc_info:
        validate_extraction_schema(doc)

    err = exc_info.value
    message = str(err)
    assert "Schema Validation Error" in message, f"{case_name}: unexpected message {message!r}"
    assert err.path, f"{case_name}: expected non-empty error path"
    assert err.detail, f"{case_name}: expected non-empty error detail"

    if check_pydantic:
        with pytest.raises(ValidationError):
            ExtractionContract.model_validate(doc)


@pytest.mark.parametrize(
    ("case_name", "mutate"),
    [
        ("empty_evidence_files", lambda d: d["product"].__setitem__("evidence_files", [])),
        ("schema_version_2_0", lambda d: d.__setitem__("$schema_version", "2.0")),
        ("unknown_k8s_hints", lambda d: d["containers"][0].__setitem__("k8s_hints", {"ns": "x"})),
        ("bad_entity_ref", lambda d: d["relationships"][0].__setitem__("source", "component:a.b")),
    ],
)
def test_validate_contract_cli_reports_schema_validation_error(
    tmp_path: Path,
    case_name: str,
    mutate: Callable[[dict[str, Any]], None],
) -> None:
    doc = copy.deepcopy(_load_fixture())
    mutate(doc)

    bad_file = tmp_path / f"{case_name}.json"
    bad_file.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")

    res = _run_validate_script(str(bad_file))
    assert res.returncode == 1, f"{case_name}: expected exit code 1, got {res.returncode}"
    assert "FAIL" in res.stdout
    assert "Schema Validation Error" in res.stdout
