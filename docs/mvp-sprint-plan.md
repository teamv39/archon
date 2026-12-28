# План Minimal-MVP к защите (19–24 декабря 2026)

> Оперативный план на 4 дня (4 человека в параллель). Не заменяет [`ROADMAP.md`](ROADMAP.md) и не отменяет принятые ADR — фиксирует честный сквозной срез, который реально собрать, понять и показать на защите 24 декабря.

## Сроки

- **19 декабря:** согласование плана и контрактов в команде.
- **20 декабря:** сборка и загрузка презентации; старт разработки каркасов.
- **21–22 декабря:** параллельная реализация 4 треков и стыковка через Docker Compose.
- **23 декабря:** сквозной прогон демо, багфиксы, репетиция вопросов и ответов.
- **24 декабря:** защита.

## Что реально есть на старте

- **`archon` (`dev`):**
  - Extraction Contract v1.0 ([`extraction-v1.json`](architecture/contracts/extraction-v1.json), [`extraction_v1.py`](architecture/contracts/extraction_v1.py), [`kotlin-dto-spec.md`](architecture/contracts/kotlin-dto-spec.md), [`validate_contract.py`](architecture/contracts/validate_contract.py), фикстуры).
  - Транслятор графа в формат холста ([`export_canvas_graph.py`](architecture/contracts/export_canvas_graph.py)).
  - PoC-скрипты и отчёты: бенчмарк Cypher ([`RESULT.md`](../scripts/benchmark_cypher_queries/RESULT.md)), изоляция тенантов в Apache AGE ([`RESULT.md`](../scripts/postgres_spikes/tenant_isolation_research/RESULT.md)), моковый MCP ([`mcp_server.py`](../scripts/mcp_server.py)), [`docker-compose.yml`](../docker-compose.yml).
  - Документация и ADR-0001..0010 (в том числе черновики сужения скоупа [ADR-0009](adr/0009-mvp-value-core-cross-repo-impact.md) и [ADR-0010](adr/0010-mvp-minimal-stack-and-single-graph-owner.md)).
  - Прототип в ветке `feature/arch-70-find-dependents` в расчёт не берём.
- **`archon-portal` (`origin/dev`, коммит `3ce8e73`):**
  - Рабочий React + Tailwind + shadcn/ui фронтенд и Fastify BFF: авторизация (`ARCH-66`), каталог сервисов, паспорт, инбокс находок с панелью доказательств, C4-карта.
  - Готовый режим `MOCK_MODE=false` с HTTP-клиентом `backend/src/clients/coreClient.ts`.
  - Внимание: локальный чекаут может стоять на старом `main` (`705dc2a`) с удалёнными `src/pages/*.tsx` — перед работой переключиться на `origin/dev`.

## Архитектурные договорённости на MVP

1. **Стек сохраняем по [ADR-0007](adr/0007-saas-process-topology-and-packaging.md) и [`tech-stack.md`](architecture/tech-stack.md):**
   - `archon-core-service` — **Kotlin / JVM** (Spring Boot 3 или Ktor — выбрать перед стартом кода).
   - `archon-ai-service` — **Python** (детерминированный экстрактор Слоя 0 + FastMCP + CLI).
   - `archon-portal` — **TypeScript** (React + Fastify BFF, уже готов в `origin/dev`).
   - Хранилище — **PostgreSQL 16 + Apache AGE** (уже есть в `docker-compose.yml`).
2. **Единый владелец графа — `archon-core-service` (по [ADR-0010](adr/0010-mvp-minimal-stack-and-single-graph-owner.md)).** Python-сервис не подключается к PostgreSQL/AGE напрямую, а общается с ядром по HTTP.
3. **Упрощения ради срока и понятности:**
   - Без тяжёлой инфраструктуры до 24 декабря: Temporal, NATS JetStream, Redis, Qdrant, Kubernetes/gVisor, Keycloak/Casbin, OPA, Vault — выносим на слайд «Целевая архитектура / Roadmap».
   - Запуск анализа — прямой `POST /api/v1/ingest` (без очереди Temporal).
   - `resolve` — только точное сопоставление по нормализованному ключу (`METHOD /path`, имя топика), без fuzzy matching.
   - `model` — граф на текущее состояние (последний коммит), без истории версий.
   - `drift` — только структурный (`openapi.yaml` vs упоминания эндпоинтов в `docs/*.md`), без семантического LLM-сравнения.
   - Полноценный GitHub App не делаем — его роль на демо выполняет CLI-отчёт в Markdown (заготовка `pr-bot` / CI gate).

## Схема Minimal-MVP

```mermaid
flowchart LR
    repos["demo-repos<br/>3 сервиса: openapi, compose, docs"] --> extract["archon-ai-service (Python)<br/>Слой 0 extract"]
    extract -->|"POST /api/v1/ingest<br/>Extraction Contract v1.0"| core["archon-core-service (Kotlin)<br/>model + resolve + drift + REST API"]
    core <--> age[("PostgreSQL 16 + Apache AGE")]
    core -->|"GET /api/v1/services, findings, diagrams/c4"| portal["archon-portal<br/>React + Fastify BFF (MOCK_MODE=false)"]
    core -->|"GET /api/v1/impact, findings, services"| mcp["archon-ai-service (Python)<br/>FastMCP + CLI Markdown-отчёт"]
    mcp --> ide["Cursor / Claude Code / консоль"]
```

## Сценарий живого демо на 24 декабря

1. Поднимаем стенд одной командой (`docker compose up`).
2. Показываем 3 связанных демо-сервиса (`order-service`, `billing-service`, `notification-service`):
   - в **`archon-portal`**: карта C4, каталог, паспорт и инбокс находок с доказательствами (`file:line`);
   - в **Cursor / Claude Code через MCP**: вопрос «меняю API `billing-service`, кого заденет?» → вызов `find_dependents` и `check_drift` с точными путями и файлами;
   - в **консоли (CLI)**: Markdown-таблица blast radius и дрейфа (`exit code 1` при расхождении).
3. Меняем один эндпоинт или описание в `demo-repos/`, перезапускаем одну команду инжеста и показываем, что результат реально обновился во всех трёх каналах.

## Контракты между треками

### 1. Инжест: `archon-ai-service` → `archon-core-service`

- `POST /api/v1/ingest` — принимает JSON по [`extraction-v1.json`](architecture/contracts/extraction-v1.json) (плюс список упоминаний эндпоинтов из `docs/*.md` для структурного `drift` — формат согласовать в первый час работы).
- Входной JSON предварительно валидируется [`validate_contract.py`](architecture/contracts/validate_contract.py).

### 2. Витрина: `archon-portal` (`MOCK_MODE=false`) → `archon-core-service`

Точные 4 GET-эндпоинта, которые уже вызывает `archon-portal/backend/src/clients/coreClient.ts` (ветка `origin/dev`), типы — из `backend/src/types/api.ts`:

- `GET /api/v1/services` → `Service[]`
- `GET /api/v1/services/:id` → `Service`
- `GET /api/v1/findings?serviceId&status&severity` → `Finding[]`
- `GET /api/v1/diagrams/c4` → `DiagramResponse` (`viewId`, `title`, `nodes`, `edges`)

### 3. MCP и CLI: `archon-ai-service` → `archon-core-service`

- `GET /api/v1/impact?product=<slug>&depth=<1..5>` → затронутые потребители, путь и `evidence_files`.
- `GET /api/v1/findings?serviceId=<slug>` → структурный дрейф для `check_drift`.
- `GET /api/v1/services/:id` → паспорт и контракты для `get_service_contract`.

## Разделение на 4 параллельных трека

| Трек | Сервис и стек | Задачи | Критерий готовности |
| :--- | :--- | :--- | :--- |
| **1. Ядро графа** | `archon-core-service` (Kotlin + PostgreSQL/AGE) | DTO по [`kotlin-dto-spec.md`](architecture/contracts/kotlin-dto-spec.md) (`kotlinx.serialization`), `POST /api/v1/ingest` с записью в AGE (`tenant_<id>`), точный `resolve` (`RESOLVES_TO`), алгоритмы `find_dependents` и структурного `drift` | Юнит- и интеграционные тесты проходят; граф реально строится из JSON 3 демо-сервисов |
| **2. API ядра** | `archon-core-service` (Kotlin: Spring Boot 3 или Ktor) | 4 GET-эндпоинта для `archon-portal` + `GET /api/v1/impact` для MCP. Опционально: сохранение статуса находки в PostgreSQL (мини-`assurance`) | Ответы строго соответствуют `archon-portal/backend/src/types/api.ts`; CORS/ошибки/404 работают |
| **3. Экстрактор + MCP + CLI** | `archon-ai-service` (Python) + `demo-repos/` | 3 тестовых сервиса (`openapi.yaml`, `docker-compose.yml`, `docs/ARCHITECTURE.md`, ссылки в коде), детерминированный парсер Слоя 0 → валидный JSON → `POST /api/v1/ingest`. Тонкий FastMCP (ходит по HTTP в ядро) + CLI Markdown-отчёт (`exit code 1` при дрейфе) | Выход парсера проходит `validate_contract.py`; MCP отвечает из Cursor/Claude Code; CLI печатает таблицу с `file:line` |
| **4. Витрина + Compose + Преза** | `archon-portal` (React + Fastify BFF) + Docker Compose | Переключить портал на `origin/dev`, включить `MOCK_MODE=false` на `CORE_SERVICE_URL`, проверить все 4 экрана на живых данных. Собрать общий Compose-запуск, оформить презентацию (20.12) и прогнать сценарий защиты | Всё поднимается одной командой; в портале видны реальные сервисы, связи и находки; преза готова |

## План по дням

- **19 декабря:** утвердить треки, выбрать фреймворк Kotlin (Spring Boot 3 vs Ktor), зафиксировать формат блока упоминаний эндпоинтов из `docs/*.md` для `drift`.
- **20 декабря:**
  - собрать и загрузить презентацию (честное разделение: Minimal-MVP vs целевая архитектура);
  - поднять скелеты `archon-core-service`, `demo-repos/` и переключить `archon-portal` на `origin/dev`.
- **21 декабря:** завершить базовые части треков 1, 2 и 3 (инжест в AGE, точный `resolve`, парсер Слоя 0, 4 GET-эндпоинта).
- **22 декабря:** состыковать все 4 части через Docker Compose (`portal` с `MOCK_MODE=false`, FastMCP по HTTP к ядру, CLI-отчёт).
- **23 декабря:** прогон живого сценария «правка файла → обновление везде», снятие финальных скриншотов/бэкап-видео, репетиция вопросов комиссии (каждый разбирает свой трек и общую схему).
- **24 декабря:** защита.

## Открытые решения перед стартом кода

- [ ] Кто какой трек (1–4) берёт.
- [ ] Фреймворк для `archon-core-service`: **Spring Boot 3** или **Ktor** (в [`tech-stack.md`](architecture/tech-stack.md) оба разрешены).
- [ ] Нужен ли минимум `assurance` (PATCH статуса находки в БД) для живых кликов в инбоксе портала, или оставляем только чтение.
- [ ] Проверить и переключить локальный `archon-portal` на `origin/dev` (убедиться, что ничего важного не потеряно в удалённых `src/pages/*.tsx`).
- [ ] Получить и учесть формат/обязательные пункты презентации на 20 декабря.

## Чек-лист готовности к защите

- [ ] Весь стенд (Postgres/AGE, `archon-core-service`, `archon-ai-service`, `archon-portal`) поднимается одной командой.
- [ ] Изменение файла в `demo-repos/` отражается в портале, MCP и CLI после перезапуска инжеста.
- [ ] В презентации нет обещаний, которых нет в демо: тяжёлая инфра и LLM-drift явно вынесены в целевую архитектуру / Roadmap.
- [ ] Есть резервная запись/скриншоты демо на случай проблем с сетью или ноутбуком.
- [ ] Каждый участник может на пальцах объяснить свою часть и общий поток данных.
