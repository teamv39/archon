# `mcp` — сервер Model Context Protocol для AI-агентов

Статус: new  
Компетенция: сетевые протоколы (MCP, JSON-RPC), интеграция с AI-агентами (Cursor, Copilot, Claude Code)  
Зависит от: model (API запросов к графу), assurance (статусы находок и рисков), policies (правила архитектуры), platform (аутентификация и права)  
Используется: — (терминальный канал)

## Назначение

Обеспечивает прямое подключение AI-агентов (Cursor, Copilot, Claude Code, внутренние агенты) к актуальному архитектурному контексту компании по протоколу Model Context Protocol (MCP). 

Без этого модуля агенты вынуждены угадывать зависимости или сканировать чужие репозитории целиком, сжигая контекстное окно и галлюцинируя. `mcp` превращает Archon в живой Context Layer для агентной разработки (ADLC).

## Что делает

- Реализует серверную спецификацию Model Context Protocol (JSON-RPC поверх HTTP/SSE или stdio).
- Экспортирует **ресурсы (MCP Resources)**:
  - Архитектурная топология сервиса: входящие и исходящие вызовы, слои.
  - Спецификации контрактов: OpenAPI схемы, DTO, Kafka/NATS топики.
  - Архитектурные инварианты и правила (`policies`), запрещающие антипаттерны (прямой доступ в чужую БД, обход шлюзов).
- Предоставляет **инструменты (MCP Tools)**:
  - `get_service_context(service_id)` — получение паспорта и связей сервиса.
  - `find_dependents(product, depth=2)` — анализ влияния: кого в других репозиториях заденет изменение продукта, с путём связей и `evidence_files` (реализован в ARCH-70, см. ниже). Параметр `contract_id` вернётся с API-контрактами в Extraction Contract v1.1.
  - `check_compliance(proposed_call)` — проверка допустимости вызова по политикам.
  - `get_finding_status(finding_id)` — проверка принятых компромиссов из `assurance`.
- Предоставляет **промпты (MCP Prompts)**: структурированные системные инструкции для кодогенерации с учетом соглашений проекта.

**Не делает:**
- Не парсит код и не строит граф сам (это делают `extract`, `interpret`, `model`).
- Не хранит код и не исполняет код на стороне агента.
- Не принимает архитектурных решений (это делает человек через `assurance` и портал).

## Интерфейсы

- **Вход:** Query API модуля `model` (доступ к графу связей), API `assurance`, валидация токенов через `platform`.
- **Выход:** клиентам MCP (IDE-агентам) в формате JSON-RPC.

## Реализация MVP: `find_dependents` (ARCH-70)

Код: [`archon-ai-service/`](../../../archon-ai-service/README.md). Правила распространения влияния — в [`data-model.md`](../data-model.md#склейка-и-анализ-влияния).

Ответ на `find_dependents(product="billing-service")` на демо-сиде (сокращён):

```json
{
  "product": "billing-service",
  "depth": 2,
  "affected_products": ["notification-service", "order-service"],
  "dependents": [
    {
      "key": "order-service/container:order-api",
      "type": "container",
      "product": "order-service",
      "depth": 1,
      "needs_review": false,
      "path": [{
        "relationship": "rel-order-billing",
        "from": "order-service/container:order-api",
        "to": "order-service/external:billing-service",
        "kind": "api_call",
        "label": "создает инвойс на оплату заказа",
        "evidence_files": ["src/main/kotlin/com/acme/order/client/BillingClient.kt:42"]
      }]
    }
  ]
}
```

- `type`: `container` или `product` — потребитель в другом продукте тенанта; `external` — система, известная только из чужого скана (`seen_in`), например клиентское приложение.
- `needs_review: true` и `review_reasons` — на пути есть связь с `confidence` ниже 0,8 или с сомнением экстрактора (`uncertainties`).
- Ограничения MVP: граф читается напрямую из AGE и целиком в память (до Query API ядра, ADR-0010); без авторизации по токену тенанта (тенант задаётся `ARCHON_TENANT`).

## Данные

Собственного постоянного состояния не хранит. Является тонким транслятором между Knowledge Graph и протоколом MCP. Кэширует частые запросы контекста в памяти (Redis / in-memory).

## Форма деплоя

В соответствии с [ADR-0007](../../adr/0007-saas-process-topology-and-packaging.md) и [`deployment.md`](../deployment.md):
- Для фазы MVP и R&D хостится как FastMCP-сервер в составе **`archon-ai-service`** (Python, SSE/JSON-RPC порт `:8000`, маршрут `/mcp/*` за Ingress).
- Доступ защищен токенами авторизации организации (Scoped API Tokens по OQ-24).

## Открытые вопросы

- [OQ-24](../open-questions.md#oq-24-модель-авторизации-прав-и-аудита-запросов-к-mcp-server) — гранулярная авторизация агентов (read-only per repo vs org-wide) и аудит запросов.
- OQ-8 закрыт в [ADR-0007](../../adr/0007-saas-process-topology-and-packaging.md).

## Решения

- [ADR-0006](../../adr/0006-saas-delivery-model-and-ai-native-source-of-truth.md) — введение MCP Server как ключевой точки взаимодействия продукта.
- [ADR-0007](../../adr/0007-saas-process-topology-and-packaging.md) — физическое размещение FastMCP в `archon-ai-service` для MVP.
