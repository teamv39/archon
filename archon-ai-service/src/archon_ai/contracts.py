"""Extraction Contract v1.0 & defense IngestPayload Pydantic v2 models.

Strictly synchronized with:
- docs/architecture/contracts/extraction-v1.json (Draft 2020-12)
- docs/architecture/contracts/extraction_v1.py
- defense/contract.md and archon-core-service/src/main/kotlin/Model.kt

Note: Kotlin core uses Json { explicitNulls = false; encodeDefaults = true }
with default ignoreUnknownKeys = false. Every model here uses extra="forbid".
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal, Optional

from jsonschema import Draft202012Validator, FormatChecker
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SLUG_PATTERN = r"^[a-z0-9][a-z0-9-]{0,63}$"
ENTITY_REF_PATTERN = r"^(product|container|external):[a-z0-9][a-z0-9-]*$"
DOT_PATH_PATTERN = r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+|\[\d+\])*$"
COMMIT_SHA_PATTERN = r"^[a-f0-9]{7,40}$"

HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE"})


class ContractConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


Slug = Annotated[str, Field(pattern=SLUG_PATTERN)]
EntityRef = Annotated[str, Field(pattern=ENTITY_REF_PATTERN)]
DotPath = Annotated[str, Field(pattern=DOT_PATH_PATTERN)]
CommitSha = Annotated[str, Field(pattern=COMMIT_SHA_PATTERN)]
EvidenceFile = Annotated[str, Field(min_length=1)]
Confidence = Annotated[float, Field(ge=0.0, le=1.0)]


class Repository(ContractConfig):
    url: str = Field(..., description="URL репозитория в VCS")
    commit_sha: CommitSha
    default_branch: str
    primary_language: Optional[str] = None
    scanned_at: datetime


class Product(ContractConfig):
    slug: Slug
    name: str = Field(min_length=1)
    team_slug: Slug
    team_name: str = Field(min_length=1)
    business_description: Optional[str] = None
    tech_description: Optional[str] = None
    tags: Optional[list[str]] = None
    evidence_files: list[EvidenceFile] = Field(min_length=1)


ContainerKind = Literal["service", "database", "cache", "queue", "storage", "job", "other"]


class Container(ContractConfig):
    slug: Slug
    name: str = Field(min_length=1)
    kind: ContainerKind
    technology: Optional[str] = None
    description: Optional[str] = None
    evidence_files: list[EvidenceFile] = Field(min_length=1)


class ExternalSystem(ContractConfig):
    slug: Slug
    name: str = Field(min_length=1)
    scope: Literal["internal", "external"]
    description: Optional[str] = None
    owner: Optional[str] = None
    tags: Optional[list[str]] = None
    evidence_files: list[EvidenceFile] = Field(min_length=1)


RelationshipKind = Literal["api_call", "data", "event", "sync", "async", "other"]


class Relationship(ContractConfig):
    id: Optional[Slug] = None
    source: EntityRef
    target: EntityRef
    label: str = Field(min_length=1)
    technology: Optional[str] = None
    kind: RelationshipKind
    direction: Literal["outbound", "inbound"] = "outbound"
    inferred_from: Optional[list[str]] = None
    confidence: Optional[Confidence] = None
    evidence_files: list[EvidenceFile] = Field(min_length=1)

    @field_validator("inferred_from")
    @classmethod
    def _inferred_from_ids_valid(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        if value is None:
            return value
        for ref in value:
            if not re.fullmatch(SLUG_PATTERN, ref):
                raise ValueError(f"invalid relationship id in inferred_from: {ref!r}")
        return value


class FlowStep(ContractConfig):
    order: int = Field(ge=1)
    from_: EntityRef = Field(alias="from")
    to: EntityRef
    action: str = Field(min_length=1)
    parallel_group: Optional[int] = Field(default=None, ge=1)
    evidence_files: Optional[list[EvidenceFile]] = None


class Flow(ContractConfig):
    slug: Slug
    name: str = Field(min_length=1)
    description: Optional[str] = None
    steps: list[FlowStep] = Field(min_length=1)
    evidence_files: list[EvidenceFile] = Field(min_length=1)


class Uncertainty(ContractConfig):
    field: DotPath
    reason: str = Field(min_length=1)
    confidence: Confidence


class ExtractionContract(ContractConfig):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_version: str = Field(
        default="1.0",
        alias="$schema_version",
        pattern=r"^\d+\.\d+$",
    )

    repository: Repository
    product: Product
    containers: Optional[list[Container]] = None
    external_systems: Optional[list[ExternalSystem]] = None
    relationships: Optional[list[Relationship]] = None
    flows: Optional[list[Flow]] = None
    uncertainties: Optional[list[Uncertainty]] = None


def normalize_operation_key(method: str, path: str) -> str:
    clean_path = path.rstrip("/") or "/"
    return f"{method.upper()} {clean_path}"


class Operation(ContractConfig):
    """Exact mirror of Kotlin Operation(method, path, file, line) in Model.kt."""

    method: str
    path: str
    file: str
    line: int = Field(gt=0)

    @field_validator("method")
    @classmethod
    def _valid_method(cls, value: str) -> str:
        upper = value.upper()
        if upper not in HTTP_METHODS:
            raise ValueError(f"Unsupported HTTP method: {value!r}")
        return upper

    @field_validator("path")
    @classmethod
    def _valid_path(cls, value: str) -> str:
        if not value.startswith("/") or any(ch.isspace() for ch in value):
            raise ValueError(f"Invalid operation path: {value!r}")
        return value

    @field_validator("file")
    @classmethod
    def _valid_file(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Operation file must not be blank")
        return value

    @property
    def key(self) -> str:
        return normalize_operation_key(self.method, self.path)

    @property
    def location(self) -> str:
        return f"{self.file}:{self.line}"


class IngestPayload(ContractConfig):
    """Exact mirror of Kotlin Input in Model.kt for POST /api/v1/ingest."""

    extraction: ExtractionContract
    endpoints: list[Operation]
    doc_mentions: list[Operation]
    topics: list[str] = Field(default_factory=list)

    @field_validator("topics")
    @classmethod
    def _valid_topics(cls, value: list[str]) -> list[str]:
        for topic in value:
            if not topic.strip():
                raise ValueError("Topic name must not be blank")
        return value

    @model_validator(mode="after")
    def _unique_endpoints(self) -> "IngestPayload":
        keys = [op.key for op in self.endpoints]
        if len(set(keys)) != len(keys):
            raise ValueError("Duplicate endpoints detected in IngestPayload.endpoints")
        return self

    def to_wire_dict(self) -> dict[str, Any]:
        """Serialize cleanly for Kotlin kotlinx.serialization (no nulls, no unknown keys)."""
        return json.loads(self.model_dump_json(by_alias=True, exclude_none=True))

    def to_extraction_dict(self) -> dict[str, Any]:
        """Serialize pure ExtractionContract v1.0."""
        return json.loads(self.extraction.model_dump_json(by_alias=True, exclude_none=True))


def find_schema_path(override: str | Path | None = None) -> Path:
    candidates: list[Path] = []
    if override:
        candidates.append(Path(override))
    env_override = os.getenv("ARCHON_SCHEMA_PATH")
    if env_override:
        candidates.append(Path(env_override))

    here = Path(__file__).resolve()
    # archon-ai-service/src/archon_ai/contracts.py -> repo root is parents[3]
    for parent in here.parents:
        candidates.append(parent / "docs" / "architecture" / "contracts" / "extraction-v1.json")
        candidates.append(parent / "extraction-v1.json")

    for candidate in candidates:
        if candidate.is_file():
            return candidate

    raise FileNotFoundError(
        "Could not locate extraction-v1.json. Set ARCHON_SCHEMA_PATH to its path."
    )


@lru_cache(maxsize=4)
def _load_validator(schema_path: str) -> Draft202012Validator:
    schema = json.loads(Path(schema_path).read_text(encoding="utf-8"))
    checker = FormatChecker()

    @checker.checks("date-time", ValueError)
    def _check_rfc3339_datetime(instance: object) -> bool:
        if not isinstance(instance, str):
            return True
        if "T" not in instance and "t" not in instance:
            return False
        parsed = datetime.fromisoformat(instance)
        return parsed.tzinfo is not None

    return Draft202012Validator(schema, format_checker=checker)


class SchemaValidationError(ValueError):
    """Raised when an Extraction Contract JSON document fails Draft 2020-12 validation."""

    def __init__(self, path: str, detail: str) -> None:
        self.path = path
        self.detail = detail
        super().__init__(f"Schema Validation Error at {path}: {detail}")


def validate_extraction_schema(
    extraction: dict[str, Any],
    schema_path: str | Path | None = None,
) -> None:
    path = find_schema_path(schema_path)
    validator = _load_validator(str(path))
    errors = sorted(validator.iter_errors(extraction), key=lambda e: list(e.absolute_path))
    if errors:
        first = errors[0]
        error_path = ".".join(str(part) for part in first.absolute_path) or "$root"
        raise SchemaValidationError(error_path, first.message)
