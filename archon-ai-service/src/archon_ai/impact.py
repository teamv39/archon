"""Анализ влияния: кого заденет изменение продукта (ADR-0009, ARCH-70).

Правила распространения влияния по рёбрам графа:

- `DEPENDS_ON` с kind `api_call`, `data`, `sync`, `other`: изменение цели задевает
  источник (кто вызывает, тот и страдает).
- `DEPENDS_ON` с kind `event`, `async`: изменение источника (публикатора) задевает
  цель (потребителя).
- `direction: inbound` меняет источник и цель местами до применения правил.
- `RESOLVES_TO` (тень системы в чужом скане -> настоящий узел): одна и та же
  сущность, влияние проходит в обе стороны без увеличения глубины.
- Контейнер -> его продукт: если затронут контейнер, затронут и продукт как целое
  (чужие сканы ссылаются на продукт, а не на контейнер). Без увеличения глубины.

Глубина — число пройденных рёбер `DEPENDS_ON`.
"""

from collections import deque
from dataclasses import dataclass

from archon_ai.graph import Snapshot

PRODUCER_KINDS = {"event", "async"}
REVIEW_CONFIDENCE = 0.8
MAX_DEPTH = 5


@dataclass(frozen=True)
class Step:
    to: str
    cost: int  # 1 для DEPENDS_ON, 0 для тождества
    relationship: dict | None = None


def _impact_adjacency(snap: Snapshot) -> dict[str, list[Step]]:
    adj: dict[str, list[Step]] = {}

    def add(frm: str, step: Step) -> None:
        adj.setdefault(frm, []).append(step)

    for e in snap.edges:
        src, dst, props = e["src"], e["dst"], e["props"]
        if e["type"] == "DEPENDS_ON":
            a, b = (dst, src) if props.get("direction") == "inbound" else (src, dst)
            changed, affected = (a, b) if props.get("kind") in PRODUCER_KINDS else (b, a)
            add(changed, Step(affected, 1, {"from": a, "to": b, **props}))
        elif e["type"] == "RESOLVES_TO":
            add(src, Step(dst, 0))
            add(dst, Step(src, 0))
        elif e["type"] == "CONTAINS" and snap.nodes.get(dst, {}).get("label") == "Container":
            add(dst, Step(src, 0))  # контейнер -> продукт
    return adj


def _owner(snap: Snapshot, key: str) -> str | None:
    node = snap.nodes.get(key, {})
    return key if node.get("label") == "Product" else node.get("product_slug")


def _needs_review(path: list[dict]) -> list[str]:
    reasons = []
    for rel in path:
        conf = rel.get("confidence")
        if conf is not None and conf < REVIEW_CONFIDENCE:
            reasons.append(f"{rel['id']}: confidence {conf}")
        for u in rel.get("uncertainties") or []:
            reasons.append(f"{rel['id']}: {u['reason']}")
    return reasons


def find_dependents(snap: Snapshot, product: str, depth: int = 2) -> dict:
    if product not in snap.nodes or snap.nodes[product]["label"] != "Product":
        known = sorted(k for k, n in snap.nodes.items() if n["label"] == "Product")
        return {"error": f"продукт {product!r} не найден в графе", "known_products": known}
    depth = max(1, min(depth, MAX_DEPTH))
    adj = _impact_adjacency(snap)
    resolved = {e["src"] for e in snap.edges if e["type"] == "RESOLVES_TO"}

    start = {product} | {e["dst"] for e in snap.edges if e["type"] == "CONTAINS" and e["src"] == product}
    best: dict[str, tuple[int, list[dict]]] = {k: (0, []) for k in start}
    queue = deque((k, 0, []) for k in start)
    while queue:  # 0-1 BFS: переходы-тождества идут в начало очереди
        key, d, path = queue.popleft()
        if best.get(key, (MAX_DEPTH + 1,))[0] < d:
            continue
        for step in adj.get(key, []):
            nd = d + step.cost
            if nd > depth:
                continue
            npath = path + [step.relationship] if step.relationship else path
            if step.to not in best or best[step.to][0] > nd:
                best[step.to] = (nd, npath)
                (queue.appendleft if step.cost == 0 else queue.append)((step.to, nd, npath))

    dependents = []
    for key, (d, path) in best.items():
        node = snap.nodes.get(key, {})
        label, owner = node.get("label"), _owner(snap, key)
        if owner == product and label != "ExternalSystem":
            continue  # сам продукт и его контейнеры
        if label == "ExternalSystem" and key in resolved:
            continue  # тень известной системы, сама система уже в результате
        if label == "ExternalSystem" and owner == product and not path:
            continue
        if label == "Product" and not path:
            continue
        entry = {
            "key": key,
            "name": node.get("name"),
            "type": {"Product": "product", "Container": "container"}.get(label, "external"),
            "product": owner if label != "ExternalSystem" else None,
            "seen_in": owner if label == "ExternalSystem" else None,
            "depth": d,
            "path": [
                {
                    "relationship": rel["id"],
                    "from": rel["from"],
                    "to": rel["to"],
                    "kind": rel.get("kind"),
                    "label": rel.get("label"),
                    "technology": rel.get("technology"),
                    "confidence": rel.get("confidence"),
                    "evidence_files": rel.get("evidence_files", []),
                }
                for rel in path
            ],
        }
        reasons = _needs_review(path)
        entry["needs_review"] = bool(reasons)
        if reasons:
            entry["review_reasons"] = reasons
        dependents.append(entry)

    # Продукт целиком показываем, только если ни один его контейнер не попал в результат.
    with_containers = {x["product"] for x in dependents if x["type"] == "container"}
    dependents = [x for x in dependents if not (x["type"] == "product" and x["key"] in with_containers)]
    dependents.sort(key=lambda x: (x["depth"], x["product"] or x["seen_in"] or "", x["key"]))
    products = sorted({x["product"] for x in dependents if x["product"]})
    return {"product": product, "depth": depth, "affected_products": products, "dependents": dependents}
