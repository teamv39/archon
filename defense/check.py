"""Integration fixture for the isolated defense database. No extractor required."""
import argparse
import json
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:18080/api/v1"
BILLING = "billing-service"
ORDER = "order-service"
NOTIFY = "notification-service"


def fixture(slug, path, description, target=None, call=None):
    entry = {
        "$schema_version": "1.0",
        "repository": {
            "url": f"https://example.org/{slug}", "commit_sha": "abcdef0",
            "default_branch": "main", "scanned_at": "2026-12-20T10:00:00Z",
            "primary_language": "Kotlin" if slug != NOTIFY else "Python",
        },
        "product": {
            "slug": slug, "name": slug, "team_slug": "v39", "team_name": "Team V39",
            "business_description": description, "evidence_files": ["openapi.yaml:1"],
        },
    }
    if target:
        entry["external_systems"] = [{
            "slug": target, "name": target, "scope": "internal",
            "evidence_files": ["src/client.py:12"],
        }]
        entry["relationships"] = [{
            "source": f"product:{slug}", "target": f"external:{target}",
            "kind": "api_call", "label": call, "technology": "HTTP",
            "evidence_files": [f"{slug}/src/client.py:12"],
        }]
    op = dict(method="POST", path=path, file=f"{slug}/openapi.yaml", line=8)
    return dict(extraction=entry, endpoints=[op], doc_mentions=[
        dict(op, file=f"{slug}/docs/ARCHITECTURE.md", line=5)
    ])


def examples():
    return [
        fixture(NOTIFY, "/notifications", "Отправляет уведомления о заказах.", ORDER, "POST /orders"),
        fixture(ORDER, "/orders", "Создаёт заказ и запрашивает оплату.", BILLING, "POST /payments"),
        fixture(BILLING, "/payments", "Принимает платежи по заказам."),
    ]


def request(route, body=None, expected=200):
    data = None if body is None else json.dumps(body).encode()
    req = Request(BASE + route, data, {"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=20) as response:
            assert response.status == expected
            return json.load(response)
    except HTTPError as error:
        if error.code != expected:
            raise


def check():
    *consumers, billing = examples()
    for item in consumers + [billing]:
        request("/ingest", item)
    assert len(request("/services")) == 3
    assert not request("/findings")
    for level in ["context", "container"]:
        canvas = request("/diagrams/c4?level=" + level)
        assert canvas["level"] == level and len(canvas["edges"]) == 2
        assert all(node["data"]["status"] == "in_sync" for node in canvas["nodes"])
        assert all(edge["data"]["evidenceFiles"] for edge in canvas["edges"])
    request("/diagrams/c4?level=bad", expected=400)
    route = "/impact?product=billing-service"
    assert len(request(route)["dependents"]) == 1
    assert request(route + "&depth=5")["dependents"][-1]["path"] == [NOTIFY, ORDER, BILLING]
    request(route + "&depth=6", expected=400)
    request("/services/missing", expected=404)
    request("/ingest", dict(billing, extraction={}), 400)
    request("/ingest", dict(billing, endpoints=[]))
    assert not request(route)["dependents"]
    assert request("/findings")[0]["evidence"]["docFile"].endswith(":5")
    request("/ingest", dict(billing, doc_mentions=[]))
    assert request("/services/billing-service")["driftStatus"] == "drift_detected"
    assert len(request("/findings?serviceId=billing-service&status=NEW&severity=HIGH")) == 1
    assert not request("/findings?severity=LOW")
    print("OK: ingest, graph, impact, drift, filters, errors, repeat ingest")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "seed", "fix", "validate"])
    action = parser.parse_args().action
    if action == "validate":
        from jsonschema import Draft202012Validator, FormatChecker
        schema = json.loads((ROOT / "docs/architecture/contracts/extraction-v1.json").read_text())
        for item in examples():
            Draft202012Validator(schema, format_checker=FormatChecker()).validate(item["extraction"])
        print("OK: 3 contracts")
    elif action == "check":
        check()
    else:
        for item in examples():
            if action == "seed" and item["extraction"]["product"]["slug"] == BILLING:
                item["doc_mentions"] = []
            print(request("/ingest", item))
