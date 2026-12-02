"""Загрузчик сида: преобразование контракта и сквозной сценарий на AGE."""

import json
import os
from pathlib import Path

import psycopg
import pytest

from archon_ai.graph import AgeGraph, literal, load_snapshot
from archon_ai.impact import find_dependents
from archon_ai.seed import _uncertainties, node_key, seed

SEED = Path(__file__).parents[1] / "seed" / "demo.json"


def test_literal_escapes_quotes_and_backslashes():
    assert literal("it's \\ ok") == "'it\\'s \\\\ ok'"
    assert literal({"a": [1, None, True]}) == "{a: [1, null, true]}"
    with pytest.raises(ValueError):
        literal({"bad key": 1})


def test_node_key_follows_data_model():
    assert node_key("order-service", "container:order-api") == "order-service/container:order-api"
    assert node_key("order-service", "external:auth-db") == "order-service/external:auth-db"
    assert node_key("order-service", "product:order-service") == "order-service"


def test_uncertainty_index_points_to_entity():
    doc = {"uncertainties": [
        {"field": "relationships[5].confidence", "reason": "r", "confidence": 0.5},
        {"field": "product.team_name", "reason": "t"},
    ]}
    unc = _uncertainties(doc)
    assert unc[("relationships", 5)] == [{"field": "confidence", "reason": "r", "confidence": 0.5}]
    assert unc[("product",)][0]["field"] == "team_name"


def _db_available() -> bool:
    try:
        AgeGraph.connect("pytest").conn.close()
        return True
    except psycopg.OperationalError:
        return False


@pytest.mark.skipif(not _db_available(), reason="нет PostgreSQL + AGE (POSTGRES_*)")
def test_demo_seed_answers_billing_scenario():
    config = json.loads(SEED.read_text())
    config["tenant"] = "pytest"
    graph = AgeGraph.connect("pytest")
    try:
        stats = seed(graph, config, SEED.parent)
        assert stats["nodes"] > 0
        result = find_dependents(load_snapshot(graph), "billing-service")
        by_key = {d["key"]: d for d in result["dependents"]}
        assert by_key["order-service/container:order-api"]["path"][0]["evidence_files"] == [
            "src/main/kotlin/com/acme/order/client/BillingClient.kt:42"
        ]
        assert by_key["notification-service/container:notification-worker"]["depth"] == 1
        assert result["affected_products"] == ["notification-service", "order-service"]
    finally:
        with graph.conn.cursor() as cur:
            cur.execute("SELECT drop_graph('tenant_pytest', true)")
        graph.conn.close()
