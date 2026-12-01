#!/usr/bin/env python3
"""
export_canvas_graph.py — эталонный транслятор графа модели в Canvas Graph v1.0.

Исполняемая спецификация модуля export (ARCH-37). Боевая реализация живёт
в archon-core-service (Kotlin) и обязана давать тот же результат на тех же
входах: выходные фикстуры в fixtures/ служат golden-тестом для неё.

Вход:
  - срез графа одного продукта в форме Extraction Contract v1.0;
  - опционально оверлей находок (assurance): {"findings": [...]}.
Выход: JSON по canvas-graph-v1.json, по одному графу на уровень C4.

Использование:
    # Напечатать граф уровня container
    python3 export_canvas_graph.py fixtures/sample-ecommerce.json \\
        --findings fixtures/sample-ecommerce-findings.json --level container

    # Проверить: выход валиден по схеме и совпадает с фикстурами
    python3 export_canvas_graph.py --check

    # Перегенерировать выходные фикстуры
    python3 export_canvas_graph.py --write-fixtures

Зависимости: jsonschema >= 4 (только для --check).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import OrderedDict
from pathlib import Path
from typing import Optional

CONTRACT_DIR = Path(__file__).resolve().parent
FIXTURES = CONTRACT_DIR / "fixtures"
SCHEMA_PATH = CONTRACT_DIR / "canvas-graph-v1.json"
SAMPLE_INPUT = FIXTURES / "sample-ecommerce.json"
SAMPLE_FINDINGS = FIXTURES / "sample-ecommerce-findings.json"
LEVELS = ("context", "container")

# Инвариант 2 Extraction Contract: confidence < 0.8 требует ревью.
REVIEW_THRESHOLD = 0.8

# Находки в этих статусах видны на холсте. fixed и false_positive отброшены:
# расхождения больше нет. accepted остаётся: риск принят, но расхождение есть.
ACTIVE_FINDING_STATUSES = {"detected", "accepted"}

# Контейнер kind -> тип узла холста (nodeTypes портала).
CONTAINER_NODE_TYPE = {
    "service": "service",
    "job": "service",
    "other": "service",
    "database": "database",
    "cache": "database",
    "storage": "database",
    "queue": "queue",
}

UNCERTAINTY_INDEX_RE = re.compile(r"^(containers|external_systems|relationships)\[(\d+)\]")


# ---------- индексы входа ----------

class GraphSlice:
    """Срез графа одного продукта: узлы, связи, сомнения, находки."""

    def __init__(self, contract: dict, findings: Optional[dict] = None) -> None:
        self.product = contract["product"]
        self.repository = contract["repository"]
        self.containers = contract.get("containers") or []
        self.externals = contract.get("external_systems") or []
        self.relationships = contract.get("relationships") or []
        self.product_ref = f"product:{self.product['slug']}"

        # id связи: из контракта, иначе позиционный (id в v1.0 необязателен).
        self.rel_ids = [
            r.get("id") or f"relationships[{i}]" for i, r in enumerate(self.relationships)
        ]

        # Причины ревью по узлам и связям: из uncertainties.
        self.node_reasons: dict[str, list[str]] = {}
        self.rel_reasons: dict[str, list[str]] = {}
        for u in contract.get("uncertainties") or []:
            target = self._resolve_uncertainty(u["field"])
            if target is None:
                continue  # flows и прочее на холст не выводятся
            space, key = target
            bucket = self.rel_reasons if space == "rel" else self.node_reasons
            bucket.setdefault(key, []).append(u["reason"])

        # Активные находки по субъекту (EntityRef или relationship:<id>).
        self.findings_by_subject: dict[str, list[dict]] = {}
        for f in (findings or {}).get("findings") or []:
            if f["status"] not in ACTIVE_FINDING_STATUSES:
                continue
            self.findings_by_subject.setdefault(f["subject"], []).append(f)

    def _resolve_uncertainty(self, field: str) -> Optional[tuple[str, str]]:
        if field == "product" or field.startswith("product."):
            return ("node", self.product_ref)
        m = UNCERTAINTY_INDEX_RE.match(field)
        if not m:
            return None
        section, idx = m.group(1), int(m.group(2))
        if section == "containers" and idx < len(self.containers):
            return ("node", f"container:{self.containers[idx]['slug']}")
        if section == "external_systems" and idx < len(self.externals):
            return ("node", f"external:{self.externals[idx]['slug']}")
        if section == "relationships" and idx < len(self.relationships):
            return ("rel", self.rel_ids[idx])
        return None

    def findings_for(self, subject: str) -> list[dict]:
        return self.findings_by_subject.get(subject, [])


# ---------- узлы ----------

def _node_flags(g: GraphSlice, ref: str, findings: list[dict]) -> dict:
    reasons = list(g.node_reasons.get(ref, []))
    return {
        "driftCount": len(findings),
        "status": "drift_detected" if findings else "in_sync",
        "needsReview": bool(reasons),
        "reviewReasons": reasons,
        "findingIds": sorted({f["id"] for f in findings}),
    }


def _node_findings(g: GraphSlice, refs: set[str], outgoing_rel_ids: list[str]) -> list[dict]:
    """Находки узла: на самом узле и на исходящих из него связях.

    Связь принадлежит вызывающей стороне: пруф вызова лежит в её коде.
    """
    found: dict[str, dict] = {}
    for ref in refs:
        for f in g.findings_for(ref):
            found[f["id"]] = f
    for rid in outgoing_rel_ids:
        for f in g.findings_for(f"relationship:{rid}"):
            found[f["id"]] = f
    return list(found.values())


def build_nodes(g: GraphSlice, level: str) -> list[dict]:
    nodes: list[dict] = []
    outgoing: dict[str, list[str]] = {}
    for rid, r in zip(g.rel_ids, g.relationships):
        outgoing.setdefault(r["source"], []).append(rid)

    # Продукт: на context схлопнут (контейнеры подняты в него), на container рамка.
    product_refs = {g.product_ref}
    product_out = list(outgoing.get(g.product_ref, []))
    if level == "context":
        for c in g.containers:
            cref = f"container:{c['slug']}"
            product_refs.add(cref)
            product_out += outgoing.get(cref, [])
    p = g.product
    pdata = {
        "title": p["name"],
        "role": "product",
        "expanded": level == "container",
        "technology": p.get("tech_description"),
        "description": p.get("business_description"),
        "owner": p.get("team_slug"),
        "evidenceFiles": list(p.get("evidence_files") or [])
        or sorted({e for c in g.containers for e in c["evidence_files"]}),
    }
    pdata.update(_node_flags(g, g.product_ref, _node_findings(g, product_refs, product_out)))
    if level == "context":
        # Сомнения по контейнерам поднимаются в продукт вместе с контейнерами.
        for c in g.containers:
            pdata["reviewReasons"] += g.node_reasons.get(f"container:{c['slug']}", [])
        pdata["needsReview"] = bool(pdata["reviewReasons"])
    nodes.append({"id": g.product_ref, "type": "system", "data": pdata})

    if level == "container":
        for c in sorted(g.containers, key=lambda c: c["slug"]):
            ref = f"container:{c['slug']}"
            data = {
                "title": c["name"],
                "role": "container",
                "kind": c["kind"],
                "technology": c.get("technology"),
                "description": c.get("description"),
                "owner": p.get("team_slug"),
                "evidenceFiles": list(c["evidence_files"]),
            }
            data.update(_node_flags(g, ref, _node_findings(g, {ref}, outgoing.get(ref, []))))
            nodes.append({
                "id": ref,
                "type": CONTAINER_NODE_TYPE[c["kind"]],
                "parentId": g.product_ref,
                "data": data,
            })

    for e in sorted(g.externals, key=lambda e: e["slug"]):
        ref = f"external:{e['slug']}"
        data = {
            "title": e["name"],
            "role": "external",
            "scope": e["scope"],
            "technology": None,
            "description": e.get("description"),
            "owner": e.get("owner"),
            "evidenceFiles": list(e["evidence_files"]),
        }
        data.update(_node_flags(g, ref, _node_findings(g, {ref}, outgoing.get(ref, []))))
        nodes.append({"id": ref, "type": "system", "data": data})
    return nodes


# ---------- рёбра ----------

def _lift(g: GraphSlice, ref: str, level: str) -> str:
    """Адрес узла на заданном уровне: на context контейнер поднимается в продукт."""
    if level == "context" and ref.startswith("container:"):
        return g.product_ref
    return ref


def _edge_from_group(g: GraphSlice, source: str, target: str,
                     members: list[tuple[str, dict]], lifted: bool) -> dict:
    rel_ids = [rid for rid, _ in members]
    rels = [r for _, r in members]

    findings: dict[str, dict] = {}
    for rid in rel_ids:
        for f in g.findings_for(f"relationship:{rid}"):
            findings[f["id"]] = f
    is_ghost = any(f["kind"] == "doc_drift" for f in findings.values())

    confs = [r["confidence"] for r in rels if r.get("confidence") is not None]
    confidence = min(confs) if confs else None

    reasons: list[str] = []
    for rid in rel_ids:
        reasons += g.rel_reasons.get(rid, [])
    if confidence is not None and confidence < REVIEW_THRESHOLD:
        reasons.insert(0, f"confidence {confidence} ниже порога {REVIEW_THRESHOLD}")

    labels = list(OrderedDict.fromkeys(r["label"] for r in rels))
    protocols = sorted({r["technology"] for r in rels if r.get("technology")})

    return {
        "id": f"lifted:{source}->{target}" if lifted else rel_ids[0],
        "source": source,
        "target": target,
        "type": "ghost" if is_ghost else "dependency",
        "data": {
            "label": "; ".join(labels),
            "kinds": sorted({r["kind"] for r in rels}),
            "protocol": ", ".join(protocols) if protocols else None,
            "isGhost": is_ghost,
            "confidence": confidence,
            "needsReview": bool(reasons),
            "reviewReasons": reasons,
            "evidenceFiles": sorted({e for r in rels for e in r["evidence_files"]}),
            "findingIds": sorted(findings),
            "lifted": lifted,
            "relationshipIds": rel_ids,
        },
    }


def build_edges(g: GraphSlice, level: str) -> list[dict]:
    if level == "container":
        # Уровень связей графа: одна связь = одно ребро, без свёртки.
        edges = [
            _edge_from_group(g, r["source"], r["target"], [(rid, r)], lifted=False)
            for rid, r in zip(g.rel_ids, g.relationships)
        ]
        return sorted(edges, key=lambda e: e["id"])

    # context: концы поднимаются, связи с одинаковой парой концов сворачиваются.
    groups: "OrderedDict[tuple[str, str], list[tuple[str, dict]]]" = OrderedDict()
    for rid, r in zip(g.rel_ids, g.relationships):
        src, tgt = _lift(g, r["source"], level), _lift(g, r["target"], level)
        if src == tgt:
            continue  # связь внутри продукта снаружи не видна
        groups.setdefault((src, tgt), []).append((rid, r))

    edges = []
    for (src, tgt), members in groups.items():
        lifted = len(members) > 1 or any(
            (r["source"], r["target"]) != (src, tgt) for _, r in members
        )
        edges.append(_edge_from_group(g, src, tgt, members, lifted))
    return sorted(edges, key=lambda e: e["id"])


# ---------- сборка ----------

DANGLING_REASON = "нет связей в графе: проверить, не потеряна ли зависимость"


def mark_dangling(nodes: list[dict], edges: list[dict]) -> None:
    """Узел без рёбер на своём уровне требует ревью (manual_check прототипа).

    Рамка продукта на уровне container не проверяется: связи у её детей.
    """
    touched = {e["source"] for e in edges} | {e["target"] for e in edges}
    for n in nodes:
        if n["data"].get("expanded") or n["id"] in touched:
            continue
        n["data"]["reviewReasons"].append(DANGLING_REASON)
        n["data"]["needsReview"] = True


def export_view(contract: dict, findings: Optional[dict], level: str) -> dict:
    if level not in LEVELS:
        raise ValueError(f"level должен быть одним из {LEVELS}")
    g = GraphSlice(contract, findings)
    nodes, edges = build_nodes(g, level), build_edges(g, level)
    mark_dangling(nodes, edges)
    title_suffix = "контекст" if level == "context" else "контейнеры"
    return {
        "$schema_version": "1.0",
        "viewId": f"{g.product['slug']}-{level}",
        "level": level,
        "title": f"{g.product['name']}: {title_suffix}",
        "revision": g.repository["commit_sha"],
        "nodes": nodes,
        "edges": edges,
    }


def _load(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def _dump(obj: dict) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def _output_fixture(level: str) -> Path:
    return FIXTURES / f"sample-ecommerce-canvas-{level}.json"


def check() -> int:
    from jsonschema import Draft202012Validator

    schema = _load(SCHEMA_PATH)
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    contract, findings = _load(SAMPLE_INPUT), _load(SAMPLE_FINDINGS)
    failures = 0
    for level in LEVELS:
        out = export_view(contract, findings, level)
        errors = sorted(validator.iter_errors(out), key=lambda e: list(e.path))
        ok_schema = not errors
        node_ids = {n["id"] for n in out["nodes"]}
        dangling = [e["id"] for e in out["edges"]
                    if e["source"] not in node_ids or e["target"] not in node_ids]
        edge_ids = [e["id"] for e in out["edges"]]
        unique = len(edge_ids) == len(set(edge_ids))
        fixture = _output_fixture(level)
        same = fixture.exists() and fixture.read_text(encoding="utf-8") == _dump(out)
        for name, ok, detail in (
            (f"{level}: валиден по canvas-graph-v1.json", ok_schema,
             "; ".join(f"{list(e.path)}: {e.message}" for e in errors[:3])),
            (f"{level}: рёбра ссылаются на существующие узлы", not dangling, ", ".join(dangling)),
            (f"{level}: id рёбер уникальны", unique, ""),
            (f"{level}: совпадает с {fixture.name}", same, "запусти --write-fixtures" if not same else ""),
        ):
            print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
            failures += 0 if ok else 1
    print("\nИТОГ: " + ("все проверки пройдены" if not failures else f"провалено проверок: {failures}"))
    return 1 if failures else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("contract", nargs="?", type=Path, help="Extraction Contract v1.0 JSON")
    ap.add_argument("--findings", type=Path, help="оверлей находок {findings: [...]}")
    ap.add_argument("--level", choices=LEVELS, default="container")
    ap.add_argument("--check", action="store_true", help="валидация и сверка с фикстурами")
    ap.add_argument("--write-fixtures", action="store_true", help="перегенерировать выходные фикстуры")
    args = ap.parse_args()

    if args.check:
        return check()
    if args.write_fixtures:
        contract, findings = _load(SAMPLE_INPUT), _load(SAMPLE_FINDINGS)
        for level in LEVELS:
            _output_fixture(level).write_text(_dump(export_view(contract, findings, level)), encoding="utf-8")
            print(f"записано: {_output_fixture(level).relative_to(CONTRACT_DIR)}")
        return 0
    if not args.contract:
        ap.error("укажи путь к контракту, --check или --write-fixtures")
    findings = _load(args.findings) if args.findings else None
    sys.stdout.write(_dump(export_view(_load(args.contract), findings, args.level)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
