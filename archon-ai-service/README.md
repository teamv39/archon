# archon-ai-service

Сборочная единица Python по [ADR-0007](../docs/adr/0007-saas-process-topology-and-packaging.md). Сейчас в ней MCP-сервер с инструментом `find_dependents`: кого в других репозиториях заденет изменение продукта, с доказательствами из кода (ARCH-70, срез [ADR-0009](../docs/adr/0009-mvp-value-core-cross-repo-impact.md)).

| Модуль | Что делает |
| :--- | :--- |
| `src/archon_ai/server.py` | FastMCP-сервер, инструмент `find_dependents(product, depth=2)` |
| `src/archon_ai/impact.py` | анализ влияния по графу; правила — [`data-model.md`](../docs/architecture/data-model.md#склейка-и-анализ-влияния) |
| `src/archon_ai/graph.py` | чтение графа тенанта `tenant_<id>` из PostgreSQL + AGE |
| `src/archon_ai/seed.py` | **временный** сид: грузит фикстуры контракта и ручную склейку. Заменяется ARCH-34 (загрузка) и ARCH-71 (`resolve`) |
| `seed/demo.json` | демо-тенант: `order-service`, `billing-service`, `notification-service` из эталона [`sample-architecture.md`](../docs/architecture/sample-architecture.md) |

## Запуск

Одной командой из корня репозитория — Postgres с AGE, сид и сервер на `http://localhost:8765/mcp`:

```bash
docker compose up -d --build postgres archon-ai-service
```

Локально (нужен [uv](https://docs.astral.sh/uv/) и запущенный `postgres` из compose):

```bash
cd archon-ai-service
uv sync
uv run archon-seed seed/demo.json   # пересоздаёт граф tenant_demo
uv run archon-mcp                   # stdio
uv run pytest                       # интеграционный тест пропускается, если БД недоступна
```

Переменные: `POSTGRES_HOST`, `POSTGRES_PORT` (по умолчанию 5455), `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `ARCHON_TENANT` (по умолчанию `demo`).

## Подключение агента

Claude Code:

```bash
claude mcp add --transport http archon http://localhost:8765/mcp
```

Cursor (`.cursor/mcp.json`):

```json
{ "mcpServers": { "archon": { "url": "http://localhost:8765/mcp" } } }
```

## Демо-сценарий

Вопрос агенту: «Я меняю API `billing-service`. Кого это заденет?»

Агент вызывает `find_dependents(product="billing-service")` и получает:

| Потребитель | Глубина | Почему | Доказательство |
| :--- | :---: | :--- | :--- |
| `order-service` / Order API | 1 | создаёт инвойс через `POST /api/v1/invoices` | `src/main/kotlin/com/acme/order/client/BillingClient.kt:42` |
| `notification-service` / Notification Worker | 1 | читает событие `order.paid`, которое публикует billing | `notification/worker.py:14` |
| Web / Mobile Client (известен из скана `order-service`) | 2 | создаёт заказы через Order API | `docs/ARCHITECTURE.md` |

Без Archon агент в репозитории `billing-service` видит только свой код: о том, что `notification-service` разбирает схему события, а `order-service` зависит от формата инвойса, ему неоткуда узнать.

## Ограничения MVP

- Граф читается напрямую из AGE целиком. По [ADR-0010](../docs/adr/0010-mvp-minimal-stack-and-single-graph-owner.md) (Proposed) читать граф должен только `model` в ядре; переход на его Query API — после ARCH-34.
- Нет авторизации по токену тенанта (ADR-0010, п. 6).
- Склейка в демо-сиде задана вручную.
