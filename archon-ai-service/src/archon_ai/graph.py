"""Доступ к графу тенанта в PostgreSQL + Apache AGE.

Граф на тенанта `tenant_<id>` (ADR-0003). По ADR-0010 (Proposed) единственный
владелец графа — модуль `model` в archon-core-service; прямое чтение AGE здесь —
временное, до Query API ядра (ARCH-34).
"""

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any

import psycopg

_AGTYPE_SUFFIX = re.compile(r"::(vertex|edge|path)\b")


def dsn_from_env() -> str:
    return "host={} port={} user={} password={} dbname={}".format(
        os.getenv("POSTGRES_HOST", "localhost"),
        os.getenv("POSTGRES_PORT", "5455"),
        os.getenv("POSTGRES_USER", "postgres"),
        os.getenv("POSTGRES_PASSWORD", "postgres"),
        os.getenv("POSTGRES_DB", "archon"),
    )


def graph_name(tenant: str) -> str:
    if not re.fullmatch(r"[a-z0-9_]{1,48}", tenant):
        raise ValueError(f"недопустимый идентификатор тенанта: {tenant!r}")
    return f"tenant_{tenant}"


def literal(value: Any) -> str:
    """Python-значение -> литерал openCypher (строки, числа, списки, карты)."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(literal(v) for v in value) + "]"
    if isinstance(value, dict):
        items = []
        for k, v in value.items():
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k):
                raise ValueError(f"недопустимый ключ свойства: {k!r}")
            items.append(f"{k}: {literal(v)}")
        return "{" + ", ".join(items) + "}"
    raise TypeError(f"тип {type(value).__name__} не поддерживается")


def parse_agtype(raw: str | None) -> Any:
    if raw is None:
        return None
    return json.loads(_AGTYPE_SUFFIX.sub("", raw))


class AgeGraph:
    def __init__(self, conn: psycopg.Connection, tenant: str):
        self.conn = conn
        self.name = graph_name(tenant)
        with conn.cursor() as cur:
            cur.execute("LOAD 'age'")
            cur.execute('SET search_path = ag_catalog, "$user", public')

    @classmethod
    def connect(cls, tenant: str, dsn: str | None = None) -> "AgeGraph":
        return cls(psycopg.connect(dsn or dsn_from_env(), autocommit=True), tenant)

    def exists(self) -> bool:
        with self.conn.cursor() as cur:
            cur.execute("SELECT 1 FROM ag_catalog.ag_graph WHERE name = %s", (self.name,))
            return cur.fetchone() is not None

    def recreate(self) -> None:
        with self.conn.cursor() as cur:
            if self.exists():
                cur.execute("SELECT drop_graph(%s, true)", (self.name,))
            cur.execute("SELECT create_graph(%s)", (self.name,))

    def cypher(self, query: str, columns: tuple[str, ...] = ("v",)) -> list[tuple]:
        if "$$" in query:
            raise ValueError("запрос не должен содержать $$")
        cols = ", ".join(f"{c} agtype" for c in columns)
        sql = f"SELECT * FROM cypher('{self.name}', $$ {query} $$) AS ({cols})"
        with self.conn.cursor() as cur:
            cur.execute(sql)
            rows = cur.fetchall() if cur.description else []
        return [tuple(parse_agtype(v) for v in row) for row in rows]


@dataclass
class Snapshot:
    """Узлы и рёбра графа тенанта, нужные для анализа влияния."""

    nodes: dict[str, dict] = field(default_factory=dict)  # key -> {label, ...properties}
    edges: list[dict] = field(default_factory=list)  # {type, src, dst, props}


def load_snapshot(graph: AgeGraph) -> Snapshot:
    snap = Snapshot()
    for (node,) in graph.cypher("MATCH (n) WHERE n.key IS NOT NULL RETURN n"):
        snap.nodes[node["properties"]["key"]] = {"label": node["label"], **node["properties"]}
    rows = graph.cypher(
        "MATCH (a)-[r]->(b) WHERE a.key IS NOT NULL AND b.key IS NOT NULL "
        "RETURN a.key, b.key, r",
        ("src", "dst", "r"),
    )
    for src, dst, rel in rows:
        snap.edges.append({"type": rel["label"], "src": src, "dst": dst, "props": rel["properties"]})
    return snap
