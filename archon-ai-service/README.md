# archon-ai-service (Трек 3 Minimal-MVP)

Python-компонент для [плана защиты](../docs/mvp-sprint-plan.md) и [контракта ядра](../defense/contract.md):
- **Слой 0 (`extract`)** — детерминированный парсер манифестов, `docker-compose.yml`, OpenAPI, `docs/*.md` и исходников без LLM и без сети.
- **Инжест (`ingest`)** — отправка строгого `IngestPayload` (`extraction`, `endpoints`, `doc_mentions`, `topics`) в `POST /api/v1/ingest` Kotlin-ядра.
- **Тонкий FastMCP (`mcp`)** — проксирует инструменты (`find_dependents`, `check_drift`, `get_service_contract`, `list_services`) и ресурсы по HTTP в `archon-core-service` (без прямого подключения к PostgreSQL/AGE по ADR-0010).
- **CLI Markdown-отчёт (`report`)** — печатает таблицы Blast Radius и Structural Drift с `file:line`, возвращает `exit code 1` при наличии дрейфа.

## Команды запуска

Из каталога `archon-ai-service/`:

```bash
uv sync --dev

# 1. Извлечь контракты всех 3 демо-сервисов в JSON (сухой прогон)
uv run archon-ai extract ../demo-repos --all --out /tmp/archon-demo-out

# 2. Загрузить 3 сервиса в запущенное Kotlin-ядро (http://127.0.0.1:18080)
uv run archon-ai ingest ../demo-repos --all

# 3. Markdown-отчёт по данным ядра (exit code 1 при дрейфе)
uv run archon-ai report --depth 2

# 4. Локальный оффлайн-отчёт прямо по demo-repos/ (без запущенного ядра)
uv run archon-ai report --offline ../demo-repos --depth 2

# 5. Запуск FastMCP (HTTP для Compose или stdio для Cursor / Claude Code)
uv run archon-ai mcp --transport http --host 127.0.0.1 --port 8765
uv run archon-ai mcp --transport stdio
```

## Подключение к Cursor / Claude Code

```json
{
  "mcpServers": {
    "archon": {
      "command": "uv",
      "args": [
        "--directory",
        "/ABSOLUTE/PATH/TO/archon/archon-ai-service",
        "run",
        "archon-ai",
        "mcp",
        "--transport",
        "stdio"
      ],
      "env": {
        "ARCHON_CORE_URL": "http://127.0.0.1:18080"
      }
    }
  }
}
```

## Тесты

```bash
cd archon-ai-service
# Контрактные и юнит-тесты (без Docker)
uv run pytest -m "not integration" -v

# Интеграционные тесты против живого стенда (PostgreSQL/AGE, Kotlin-ядро, FastMCP)
# Предварительно: docker compose -f ../compose.defense.yaml up -d --wait db core ai
ARCHON_INTEGRATION_REQUIRED=1 uv run pytest -m integration -v

# Полный прогон (интеграционные тесты пропустятся, если стенд не запущен)
uv run pytest -v
```

Переменные окружения для интеграционных тестов: `ARCHON_CORE_URL` (по умолчанию `http://127.0.0.1:18080`), `ARCHON_DB_DSN` (по умолчанию `postgresql://postgres:defense@127.0.0.1:15455/archon`), `ARCHON_MCP_URL` (по умолчанию `http://127.0.0.1:8765/mcp`), `ARCHON_INTEGRATION_REQUIRED` (`1` — падать вместо skip при недоступном стенде).
