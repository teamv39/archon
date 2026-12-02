"""Правила распространения влияния (impact.py) на маленьких графах, без БД."""

from archon_ai.graph import Snapshot
from archon_ai.impact import find_dependents


def graph(nodes: dict[str, tuple[str, str | None]], edges: list[tuple]) -> Snapshot:
    """nodes: key -> (label, product_slug); edges: (type, src, dst, props)."""
    snap = Snapshot()
    for key, (label, product) in nodes.items():
        snap.nodes[key] = {"label": label, "key": key, "name": key, "product_slug": product}
    for typ, src, dst, props in edges:
        snap.edges.append({"type": typ, "src": src, "dst": dst, "props": props})
    return snap


def rel(rid: str, kind: str = "api_call", **extra) -> dict:
    return {"id": rid, "kind": kind, "evidence_files": [f"{rid}.kt:1"], **extra}


def keys(result: dict) -> dict[str, int]:
    return {d["key"]: d["depth"] for d in result["dependents"]}


# Два продукта: a вызывает b через тень a/external:b.
BASE_NODES = {
    "a": ("Product", None),
    "a/container:api": ("Container", "a"),
    "a/external:b": ("ExternalSystem", "a"),
    "b": ("Product", None),
    "b/container:api": ("Container", "b"),
}
BASE_EDGES = [
    ("CONTAINS", "a", "a/container:api", {}),
    ("CONTAINS", "b", "b/container:api", {}),
    ("REFERENCES", "a", "a/external:b", {}),
    ("DEPENDS_ON", "a/container:api", "a/external:b", rel("r1")),
    ("RESOLVES_TO", "a/external:b", "b", {}),
]


def test_caller_depends_on_target_across_repositories():
    result = find_dependents(graph(BASE_NODES, BASE_EDGES), "b")
    assert keys(result) == {"a/container:api": 1}
    dep = result["dependents"][0]
    assert dep["product"] == "a"
    assert dep["path"][0]["evidence_files"] == ["r1.kt:1"]
    assert result["affected_products"] == ["a"]


def test_without_resolution_other_repository_is_not_reached():
    edges = [e for e in BASE_EDGES if e[0] != "RESOLVES_TO"]
    assert find_dependents(graph(BASE_NODES, edges), "b")["dependents"] == []


def test_callee_is_not_a_dependent():
    assert find_dependents(graph(BASE_NODES, BASE_EDGES), "a")["dependents"] == []


def test_event_consumer_depends_on_producer():
    nodes = {
        "p": ("Product", None),
        "p/container:api": ("Container", "p"),
        "p/container:topic": ("Container", "p"),
        "c": ("Product", None),
        "c/container:worker": ("Container", "c"),
        "c/external:topic": ("ExternalSystem", "c"),
    }
    edges = [
        ("CONTAINS", "p", "p/container:api", {}),
        ("CONTAINS", "p", "p/container:topic", {}),
        ("CONTAINS", "c", "c/container:worker", {}),
        ("DEPENDS_ON", "p/container:api", "p/container:topic", rel("pub", "event")),
        ("DEPENDS_ON", "c/external:topic", "c/container:worker", rel("sub", "event")),
        ("RESOLVES_TO", "c/external:topic", "p/container:topic", {}),
    ]
    snap = graph(nodes, edges)
    assert keys(find_dependents(snap, "p")) == {"c/container:worker": 1}
    # Потребитель события не задевает публикатора.
    assert find_dependents(snap, "c")["dependents"] == []


def test_inbound_direction_swaps_source_and_target():
    edges = [e for e in BASE_EDGES if e[0] != "DEPENDS_ON"]
    edges.append(("DEPENDS_ON", "a/external:b", "a/container:api", rel("r1", direction="inbound")))
    assert keys(find_dependents(graph(BASE_NODES, edges), "b")) == {"a/container:api": 1}


def test_depth_limits_transitive_chain_and_cycles_terminate():
    nodes = dict(BASE_NODES)
    nodes.update({"a/external:client": ("ExternalSystem", "a"), "b/external:a": ("ExternalSystem", "b")})
    edges = BASE_EDGES + [
        ("DEPENDS_ON", "a/external:client", "a/container:api", rel("r2")),
        # Обратный вызов b -> a: цикл между продуктами.
        ("DEPENDS_ON", "b/container:api", "b/external:a", rel("r3")),
        ("RESOLVES_TO", "b/external:a", "a", {}),
    ]
    snap = graph(nodes, edges)
    assert keys(find_dependents(snap, "b", depth=1)) == {"a/container:api": 1}
    deep = find_dependents(snap, "b", depth=5)
    assert keys(deep) == {"a/container:api": 1, "a/external:client": 2}
    assert deep["dependents"][1]["seen_in"] == "a"
    assert [p["relationship"] for p in deep["dependents"][1]["path"]] == ["r1", "r2"]


def test_low_confidence_and_uncertainty_mark_needs_review():
    edges = [e for e in BASE_EDGES if e[0] != "DEPENDS_ON"]
    unc = [{"field": "confidence", "reason": "только в prod-профиле", "confidence": 0.5}]
    edges.append(("DEPENDS_ON", "a/container:api", "a/external:b",
                  rel("r1", confidence=0.6, uncertainties=unc)))
    dep = find_dependents(graph(BASE_NODES, edges), "b")["dependents"][0]
    assert dep["needs_review"] is True
    assert dep["review_reasons"] == ["r1: confidence 0.6", "r1: только в prod-профиле"]


def test_unknown_product_lists_known_ones():
    result = find_dependents(graph(BASE_NODES, BASE_EDGES), "nope")
    assert result["known_products"] == ["a", "b"]
