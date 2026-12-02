"""ВРЕМЕННЫЙ загрузчик сида для ARCH-70.

Пересоздаёт граф тенанта и грузит в него документы Extraction Contract v1.0 по
docs/architecture/data-model.md. Склейка `RESOLVES_TO` берётся из явного списка
в конфиге сида, а не вычисляется.

Заменяется: загрузка — DAL модуля `model` (ARCH-34), склейка — `resolve` (ARCH-71).
Не идемпотентен: каждый запуск пересоздаёт граф.

Запуск: archon-seed seed/demo.json
"""

import argparse
import json
import re
import sys
from pathlib import Path

from archon_ai.graph import AgeGraph, literal

_UNCERTAINTY_FIELD = re.compile(r"^(product|repository)\.(.+)$|^(containers|external_systems|relationships)\[(\d+)\]\.(.+)$")


def node_key(product: str, ref: str) -> str:
    """EntityRef контракта -> ключ узла графа (data-model.md, «Ключи узлов»)."""
    kind, slug = ref.split(":", 1)
    if kind == "product":
        return slug
    return f"{product}/{kind}:{slug}"


def _uncertainties(doc: dict) -> dict[tuple, list[dict]]:
    """Сомнения контракта по адресу сущности: ('relationships', 5) -> [{field, reason, confidence}]."""
    out: dict[tuple, list[dict]] = {}
    for u in doc.get("uncertainties", []):
        m = _UNCERTAINTY_FIELD.match(u["field"])
        if not m:
            continue
        if m.group(1):
            addr, fld = (m.group(1),), m.group(2)
        else:
            addr, fld = (m.group(3), int(m.group(4))), m.group(5)
        out.setdefault(addr, []).append({"field": fld, "reason": u["reason"], "confidence": u.get("confidence")})
    return out


def contract_statements(doc: dict) -> list[str]:
    """Cypher-операторы загрузки одного документа контракта."""
    p = doc["product"]["slug"]
    unc = _uncertainties(doc)
    stmts = []

    product = {k: v for k, v in doc["product"].items()}
    product.update(key=p, uncertainties=unc.get(("product",), []))
    stmts.append(f"CREATE (:Product {literal(product)})")

    repo = dict(doc["repository"])
    stmts.append(
        f"MATCH (p:Product {{key: {literal(p)}}}) CREATE (:Repository {literal(repo)})-[:CONTAINS]->(p)"
    )

    for label, section, ref in (("Container", "containers", "container"),
                                ("ExternalSystem", "external_systems", "external")):
        for i, item in enumerate(doc.get(section, [])):
            props = {k: v for k, v in item.items() if v is not None}
            props.update(key=node_key(p, f"{ref}:{item['slug']}"), product_slug=p,
                         uncertainties=unc.get((section, i), []))
            edge = "CONTAINS" if label == "Container" else "REFERENCES"
            stmts.append(
                f"MATCH (p:Product {{key: {literal(p)}}}) CREATE (p)-[:{edge}]->(:{label} {literal(props)})"
            )

    for i, rel in enumerate(doc.get("relationships", [])):
        rel_id = rel.get("id", f"relationships[{i}]")
        props = {k: v for k, v in rel.items() if k not in ("source", "target") and v is not None}
        props.setdefault("direction", "outbound")
        props.update(id=rel_id, key=f"{p}/{rel_id}", uncertainties=unc.get(("relationships", i), []))
        stmts.append(
            f"MATCH (a {{key: {literal(node_key(p, rel['source']))}}}), "
            f"(b {{key: {literal(node_key(p, rel['target']))}}}) "
            f"CREATE (a)-[:DEPENDS_ON {literal(props)}]->(b)"
        )
    return stmts


def resolution_statement(source_key: str, target_key: str) -> str:
    return (
        f"MATCH (e:ExternalSystem {{key: {literal(source_key)}}}), (t {{key: {literal(target_key)}}}) "
        f"CREATE (e)-[:RESOLVES_TO {{resolved_by: 'manual-seed'}}]->(t)"
    )


def seed(graph: AgeGraph, config: dict, base: Path) -> dict:
    graph.recreate()
    for rel_path in config["contracts"]:
        doc = json.loads((base / rel_path).read_text(encoding="utf-8"))
        for stmt in contract_statements(doc):
            graph.cypher(stmt)
    for src, dst in config.get("resolutions", []):
        graph.cypher(resolution_statement(src, dst))
    (count,) = graph.cypher("MATCH (n) RETURN count(n)")[0]
    (edges,) = graph.cypher("MATCH ()-[r]->() RETURN count(r)")[0]
    return {"graph": graph.name, "nodes": count, "edges": edges}


def main() -> int:
    parser = argparse.ArgumentParser(description="Временный сид графа для ARCH-70")
    parser.add_argument("config", type=Path, help="JSON: tenant, contracts[], resolutions[]")
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    graph = AgeGraph.connect(config["tenant"])
    print(json.dumps(seed(graph, config, args.config.parent), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
