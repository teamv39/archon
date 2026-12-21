# Отчёт о прогоне автотестов (ARCH-54)

Дата прогона: 2026-12-21.
Ветка: `feature/arch-54-integration-tests` (от `dev`).
Окружение: Windows, Python 3.12.13 (`uv`), Docker Desktop 29.2.1 ([compose.defense.yaml](../compose.defense.yaml): `db` PostgreSQL 16 + Apache AGE 1.5.0, `core` Kotlin/Ktor, `ai` Python 3.12 / FastMCP).

Отчёт закрывает требования `ARCH-54` (#70) и пункт чек-листа допуска к защите на CodeLab ТПУ («отчёт прогона автотестов критического пути»).

## Сводка результатов

| Набор проверок | Результат | Что проверено |
| :--- | :--- | :--- |
| [validate_contract.py](../docs/architecture/contracts/validate_contract.py) | PASS (exit 0) | Метасхема Draft 2020-12, фикстура [sample-ecommerce.json](../docs/architecture/contracts/fixtures/sample-ecommerce.json), round-trip Pydantic -> JSON Schema, 8 негативных кейсов |
| [test_contract_validation.py](../archon-ai-service/tests/test_contract_validation.py) | 35 passed | 4 позитивных (метасхема, Golden Dataset, 3 сервиса `demo-repos/`, примеры `defense/check.py`), 27 параметризованных негативных кейсов (`Schema Validation Error`), 4 CLI-проверки exit code 1 |
| [test_extractor.py](../archon-ai-service/tests/test_extractor.py) | 3 passed | Слой 0 детерминированной экстракции, разрешение рёбер, оффлайн-отчёт по структурному дрейфу |
| [test_mcp_and_cli.py](../archon-ai-service/tests/test_mcp_and_cli.py) | 4 passed | `CoreHttpClient`, инструменты и ресурсы FastMCP на мок-транспорте, коды выхода CLI (`1` / `0`) |
| [test_integration_age_mcp.py](../archon-ai-service/tests/test_integration_age_mcp.py) | 6 passed | Живые E2E-тесты против `db` + `core` + `ai`: инжест `sample-ecommerce.json` и HTTP 400 на невалидный JSON, Cypher-проверки `tenant_demo` (уникальность узлов, отсутствие висячих рёбер, сверка с `public.edge_facts`, детект цикла `order-service <-> billing-service`), ацикличная фикстура (0 циклов), FastMCP `get_service_contract`, `archon://services/{id}/overview`, `find_dependents` и `check_drift` |
| `scripts/validate_docs.py` | PASS (exit 0) | Проверка отсутствия CJK-артефактов и валидности локальных Markdown-ссылок |

Итого `pytest`: **48 passed, 0 failed, 0 skipped (14.24s)**.

## Найденные и исправленные при прогоне проблемы

- `docs/architecture/contracts/validate_contract.py`: добавлен явный `encoding="utf-8"` при чтении схемы и фикстуры (на Windows `cp1251` падал на русском тексте) и единый формат ошибок `Schema Validation Error at <path>: <message>`.
- `archon-ai-service/src/archon_ai/contracts.py`: добавлено исключение `SchemaValidationError` и stdlib-проверка RFC 3339 для `format: "date-time"` (стандартный `FormatChecker()` в `jsonschema` без опциональных пакетов пропускал невалидные даты вида `"not-a-date"`).

## Команды воспроизведения

```powershell
# 1. Поднять бэкенд-часть стенда (PostgreSQL/AGE, Kotlin-ядро, FastMCP)
docker compose -f compose.defense.yaml up -d --build --wait db core ai

# 2. Валидация Extraction Contract v1.0
uv run --directory archon-ai-service python ../docs/architecture/contracts/validate_contract.py

# 3. Полный прогон pytest (включая живые интеграционные тесты)
$env:ARCHON_INTEGRATION_REQUIRED = '1'
uv run --directory archon-ai-service pytest -v

# 4. Валидация документации
python scripts/validate_docs.py --check-cjk
python scripts/validate_docs.py --check-links
```

## Фрагмент вывода прогона

```text
CORE_HEALTH={"status":"ok"}
collected 48 items

tests/test_contract_validation.py (35 tests)                            PASSED
tests/test_extractor.py::test_extract_all_demo_services_strict_contract PASSED
tests/test_extractor.py::test_resolved_edges_and_shared_db_and_topics   PASSED
tests/test_extractor.py::test_offline_structural_drift_report           PASSED
tests/test_integration_age_mcp.py::test_ingest_golden_dataset_sample_ecommerce_and_age_integrity PASSED
tests/test_integration_age_mcp.py::test_ingest_demo_repos_and_age_graph_integrity PASSED
tests/test_integration_age_mcp.py::test_acyclic_fixture_has_no_cycles_in_age PASSED
tests/test_integration_age_mcp.py::test_mcp_get_service_contract_matches_graph PASSED
tests/test_integration_age_mcp.py::test_mcp_service_overview_resources_match_age_graph PASSED
tests/test_integration_age_mcp.py::test_mcp_find_dependents_and_check_drift_match_age_and_core PASSED
tests/test_mcp_and_cli.py (4 tests)                                     PASSED

============================= 48 passed in 14.24s =============================
EXIT_PYTEST=0
```

После прогона фикстура в `teardown` автоматически восстанавливает исходные снимки трёх сервисов из `demo-repos/`.
