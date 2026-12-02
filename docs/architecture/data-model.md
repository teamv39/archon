# Модель данных Knowledge Graph

> **Статус:** Целевая модель графа для Ingestion DAL (ARCH-34) и читателей графа (`export`, `mcp`, `policies`). Согласована 2026-12-01 в ARCH-68.  
> **Источник фактов:** [Extraction Contract v1.0](contracts/README.md). Граф хранит сущности контракта, а не отдельную модель.  
> **Хранилище:** PostgreSQL 16 + Apache AGE (openCypher), граф на тенанта `tenant_<tenant_id>` ([ADR-0003](../adr/0003-source-of-truth-and-tenant-isolation.md))  
> **Навигация:** [Архитектура](README.md) | [Модуль model](modules/model.md) | [Kotlin DTO](contracts/kotlin-dto-spec.md) | [Полный индекс](../INDEX.md)

Сущности и связи архитектурного графа Archon.

> **Модель PoC.** Метки `:Service`, `:Contract`, `:Database`, `:Topic` и рёбра `CALLS`, `OWNS`, `PRODUCES` из [`seed_sample_graph.sql`](../../scripts/seed_sample_graph.sql) и [бенчмарка ARCH-19](../../scripts/benchmark_cypher_queries/benchmark_queries.sql) — модель для замера производительности AGE в Фазе 0. В DAL она не используется. Целевая модель — ниже.

## Обзор

```mermaid
flowchart LR
    Repository -->|"CONTAINS"| Product
    Product -->|"CONTAINS"| Container
    Product -->|"REFERENCES"| ExternalSystem
    Container -->|"DEPENDS_ON"| Container
    Container -->|"DEPENDS_ON"| ExternalSystem
    ExternalSystem -->|"DEPENDS_ON"| ExternalSystem
    ExternalSystem -->|"RESOLVES_TO"| Product
    Finding -->|"FOUND_IN"| Container
    Specification -->|"DESCRIBES"| Product
    Landscape -->|"CONTAINS"| Product
```

Один скан репозитория (один документ контракта) даёт один `Product` с его контейнерами, внешними системами и связями. Узлы разных продуктов в одном тенанте не склеиваются при загрузке: `external:billing-service` из скана `order-service` и продукт `billing-service` из своего скана остаются разными узлами. Склейку делает `resolve` ([OQ-7](open-questions.md#oq-7-склейка-сущностей-между-репозиториями)). Результат склейки — ребро `RESOLVES_TO` от «тени» к настоящему узлу (см. «Склейка и анализ влияния»).

## Ключи узлов

`slug` уникален только внутри одного документа контракта. В тенанте с несколькими продуктами контейнер `api` может быть у каждого из них, поэтому ключ узла в графе составной:

| Метка | Ключ `key` | Пример |
| :--- | :--- | :--- |
| `Product` | `<product_slug>` | `order-service` |
| `Container` | `<product_slug>/container:<slug>` | `order-service/container:order-api` |
| `ExternalSystem` | `<product_slug>/external:<slug>` | `order-service/external:auth-db` |

DAL делает `MERGE` по `key`, а не по `slug`. Внутри продукта ключ однозначно восстанавливается из EntityRef контракта (`container:order-api` → `order-service/container:order-api`).

## Узлы

### Product
Продукт верхнего уровня, секция `product` контракта.

**Атрибуты:** `key`, `slug`, `name`, `team_slug`, `team_name`, `business_description`, `tech_description`, `tags`, `evidence_files`, `uncertainties`.

### Container
Исполняемая или хранящая единица продукта (C2), секция `containers[]`.

**Атрибуты:** `key`, `product_slug`, `slug`, `name`, `kind` (`service` | `database` | `cache` | `queue` | `storage` | `job` | `other`), `technology`, `description`, `evidence_files`, `uncertainties`.

### ExternalSystem
Система вне продукта, как её видит этот продукт: секция `external_systems[]`.

**Атрибуты:** `key`, `product_slug`, `slug`, `name`, `scope` (`internal` | `external`), `owner`, `description`, `tags`, `evidence_files`, `uncertainties`.

`kind` у внешней системы в v1.0 нет, поэтому чужая БД отличается от сервиса только по связям (`kind: data`). Вопрос — [OQ-26](open-questions.md#oq-26-тип-внешней-системы-в-контракте).

### Repository
Источник скана, секция `repository`.

**Атрибуты:** `url`, `default_branch`, `primary_language`, `commit_sha` (последний загруженный), `scanned_at`.

### Finding
Обнаруженное отклонение, управляемое через модуль `assurance` ([ADR-0004](../adr/0004-module-decomposition-revision-1.md)).

**Категории (`kind`):**
- `policy_violation` (нарушение архитектурного правила: обход API Gateway, shared DB, циклические зависимости из `policies`)
- `doc_drift` (расхождение между кодом и документацией из `drift`)
- `reconciliation_conflict` (противоречие между AST-разбором и LLM-гипотезой из `reconcile`)

**Атрибуты:**
- `id`: уникальный идентификатор
- `kind`: категория находки
- `severity`: `critical` | `high` | `medium` | `low`
- `status`: `detected` | `accepted` | `fixed` | `false_positive`
- `relationship_id`: `id` связи `DEPENDS_ON`, если находка про связь (рёбра в AGE не могут быть концами других рёбер)
- `detected_at`: время обнаружения
- `description`: описание проблемы
- `evidence`: сниппеты кода, ссылки на файлы (`evidence_files`) и цитаты
- `resolution_rationale`: обоснование решения человека (при `accepted` или `false_positive`)
- `resolved_by`: пользователь, принявший решение
- `resolved_at`: время принятия решения

Находка про связь вешается `FOUND_IN` на вызывающую сторону (источник ребра) и хранит `relationship_id`. Так же её читает [`export`](modules/export.md#транслятор-графа-для-холста-arch-37) (`subject: relationship:<id>`).

### Specification
Документ с требованиями или архитектурным решением: ADR, техническая спека, API-спека, страница Confluence.

**Атрибуты:** `id`, `type`, `source` (`git` | `confluence` | `jira`), `url`, `title`, `last_updated`, `drift_detected`.

### Landscape (C0)
Верхнеуровневая группировка продуктов: Payment, Auth и т.п.

**Атрибуты:** `id`, `name`, `description`.

## Рёбра

| Ребро | Откуда | Куда | Источник |
| :--- | :--- | :--- | :--- |
| `CONTAINS` | `Repository` | `Product` | `repository` контракта |
| `CONTAINS` | `Product` | `Container` | `containers[]` |
| `REFERENCES` | `Product` | `ExternalSystem` | `external_systems[]` |
| `DEPENDS_ON` | `Container` \| `ExternalSystem` \| `Product` | `Container` \| `ExternalSystem` \| `Product` | `relationships[]` |
| `RESOLVES_TO` | `ExternalSystem` | `Product` \| `Container` | `resolve` (ARCH-71); до него — ручной сид ARCH-70 |
| `FOUND_IN` | `Finding` | `Product` \| `Container` \| `ExternalSystem` | `assurance` |
| `RELATES_TO` | `Finding` | `Specification` | `assurance` (опционально) |
| `DESCRIBES` | `Specification` | `Product` \| `Container` | `drift` |
| `SUPERSEDES` | `Specification` | `Specification` | для ADR |
| `CONTAINS` | `Landscape` | `Product` | `registry` |

**Свойства `DEPENDS_ON`** — поля связи контракта: `id` (из контракта или позиционный `relationships[<i>]`), `kind`, `label`, `technology`, `direction`, `confidence`, `inferred_from`, `evidence_files`, `uncertainties`.

**Свойство `uncertainties`** на узлах и `DEPENDS_ON` — сомнения экстрактора из секции `uncertainties[]` контракта: список `{field, reason, confidence}`. В контракте сомнение ссылается на сущность по индексу (`relationships[5].confidence`, `external_systems[4].owner`). Такая ссылка имеет смысл только внутри одного документа, поэтому DAL при загрузке переводит её в узел или ребро и пишет сомнение туда. `field` сохраняется как есть, чтобы было видно, какое поле под вопросом. Сомнения про `flows[...]` не пишутся: потоков в графе нет. При перезагрузке продукта свойство перезаписывается целиком.

## Склейка и анализ влияния

**`RESOLVES_TO`.** `ExternalSystem` в скане одного продукта — это «тень» системы, как её видит этот продукт. Если система есть в тенанте как продукт или как контейнер другого продукта, `resolve` связывает тень с ней ребром `RESOLVES_TO`. Цель — `Product` для сервисов (`order-service/external:billing-service` → `billing-service`) или `Container` для общих топиков и баз, у которых есть владелец (`notification-service/external:order-paid-topic` → `billing-service/container:order-paid-topic`). Свойство `resolved_by`: `exact-slug` (ARCH-71) или `manual-seed` (временный сид ARCH-70).

**Направление влияния** («кого заденет изменение X», инструмент `find_dependents` в [`mcp`](modules/mcp.md)) зависит от `kind` связи:

| Связь `a -[DEPENDS_ON]-> b` | Изменение чего задевает кого |
| :--- | :--- |
| `api_call`, `data`, `sync`, `other` | изменение `b` задевает `a` (вызывающий страдает от изменения вызываемого) |
| `event`, `async` | изменение `a` задевает `b` (потребитель страдает от изменения публикатора) |
| `direction: inbound` | `a` и `b` меняются местами до применения правил |

`RESOLVES_TO` — одна сущность, влияние проходит в обе стороны. Затронутый контейнер затрагивает свой продукт целиком: чужие сканы ссылаются на продукт, а не на контейнер. Эти переходы глубину не увеличивают, глубина — число рёбер `DEPENDS_ON`. Реализация: [`archon-ai-service/src/archon_ai/impact.py`](../../archon-ai-service/src/archon_ai/impact.py).

## Что из контракта в граф не попадает (v1.0)

- `flows[]` — сценарии нужны MCP и порталу, но в граф в ARCH-34 не грузятся. Появятся отдельной меткой, когда будет потребитель.
- API-контракты (OpenAPI, protobuf, топики как сущности) — в контракте v1.0 их нет. Метка `Contract` из PoC вернётся, когда `extract` начнёт их разбирать.

## Метаданные версионирования

Каждое изменение в графе фиксируется с метаданными:
- `version`: номер версии графа
- `timestamp`: время изменения
- `commit_sha`: коммит, который вызвал изменение (если применимо)
- `changed_by`: автор изменения

## Индексы и оптимизация

- Уникальный `key` на `Product`, `Container`, `ExternalSystem`
- Индекс по `container.kind`
- Индекс по `finding.severity` + `finding.status`
- Индекс по `repository.url`

## Примеры запросов (openCypher)

**Кто зависит от контейнера внутри продукта** (без учёта `kind` и склейки; межпродуктовый анализ — в разделе «Склейка и анализ влияния»):
```cypher
MATCH (dependent)-[:DEPENDS_ON*1..5]->(c:Container {key: "order-service/container:order-api"})
RETURN DISTINCT dependent.key
```

**Прямой доступ к чужой БД** (проверка ARCH-34 на `sample-ecommerce.json`, находит `order-api -> auth-db`):
```cypher
MATCH (c:Container)-[r:DEPENDS_ON {kind: "data"}]->(e:ExternalSystem)
RETURN c.key, e.key, r.technology, r.evidence_files
```

**Циклы внутри продукта:**
```cypher
MATCH path = (c:Container)-[:DEPENDS_ON*2..5]->(c)
RETURN [n IN nodes(path) | n.key]
```

**Все критические находки:**
```cypher
MATCH (f:Finding {severity: "critical", status: "detected"})-[:FOUND_IN]->(n)
RETURN n.key, f.kind, f.relationship_id, f.description
```

**Продукты без привязанной документации:**
```cypher
MATCH (p:Product)
WHERE NOT (:Specification)-[:DESCRIBES]->(p)
RETURN p.key
```

## Архитектура хранения и мультитенантность (ADR-0003)

Хранение графа организовано в гибридном виде на базе **PostgreSQL 16 с расширением Apache AGE**:
- **Изоляция арендаторов (Graph-per-Tenant):** каждый арендатор получает изолированный граф через `ag_catalog.create_graph('tenant_<tenant_id>')`. Графовые вершины и рёбра хранятся в отдельных системных таблицах схемы графа.
- **Гибридный доступ:** платформенные метаданные (пользователи, роли, квоты, токены) хранятся в стандартных реляционных таблицах PostgreSQL, а архитектурные связи запрашиваются через openCypher-функцию `cypher('tenant_<tenant_id>', $$ MATCH ... $$)`.
- **Эволюция схемы:** модель графа расширяется добавлением новых меток вершин и рёбер без блокирующих DDL-миграций реляционных таблиц. Любые архитектурные изменения модели фиксируются через ADR.
