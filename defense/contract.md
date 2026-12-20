# Контракт для трека 3

Ядро слушает `http://127.0.0.1:18080` на хосте и `http://core:8080` внутри Compose. Все пути ниже начинаются с `/api/v1`. Версия для стенда 20 декабря, один тенант `tenant_demo`.

## POST /ingest

В одном POST передай снимок одного сервиса как JSON. Повторный запрос заменяет снимок по `product.slug`. Сервисы можно загружать в любом порядке. Успех возвращает HTTP 200 и `{"product":"billing-service"}`. Ошибка входных данных возвращает 400.

```json
{
  "extraction": {
    "$schema_version": "1.0",
    "repository": {
      "url": "https://example.org/billing-service",
      "commit_sha": "abcdef0",
      "default_branch": "main",
      "scanned_at": "2026-12-20T10:00:00Z"
    },
    "product": {
      "slug": "billing-service",
      "name": "billing-service",
      "team_slug": "v39",
      "team_name": "Team V39",
      "evidence_files": ["billing-service/openapi.yaml:1"]
    }
  },
  "endpoints": [
    {"method":"POST","path":"/payments","file":"billing-service/openapi.yaml","line":8}
  ],
  "doc_mentions": [],
  "topics": ["order.paid"]
}
```

- Только поле `extraction` проверяется по [Extraction Contract v1.0](../docs/architecture/contracts/extraction-v1.json). Все расширения находятся снаружи.
- `doc_mentions` обязателен. Элементы имеют тот же формат, что и `endpoints`. Для Markdown укажи путь к документу и номер строки с единицы. Пустой список означает, что упоминаний нет.
- `topics` содержит имена публикуемых топиков. При отсутствии можно опустить.
- Для связи добавь провайдера в `external_systems` потребителя. В `relationships` укажи вызов от потребителя к провайдеру. Для HTTP передай `kind=api_call` и метку вида `POST /payments`. Для событий передай `kind=event` и точное имя топика. В граф попадут только совпавшие ключи. Метод приводится к верхнему регистру, конечный слеш пути игнорируется.

```json
{
  "source": "product:order-service",
  "target": "external:billing-service",
  "kind": "api_call",
  "label": "POST /payments",
  "technology": "HTTP",
  "evidence_files": ["order-service/src/client.py:12"]
}
```

## Методы для MCP и CLI

`GET /impact?product=billing-service&depth=1` возвращает по одному кратчайшему пути от потребителя к провайдеру. Глубина от 1 до 5, по умолчанию 1. Неизвестный сервис даёт 404.

```json
{
  "product": "billing-service",
  "depth": 1,
  "dependents": [
    {"product":"order-service","path":["order-service","billing-service"],"evidence_files":["order-service/src/client.py:12"]}
  ]
}
```

- `GET /findings?serviceId=billing-service` возвращает массив. Для отчёта бери `title`, `severity`, `evidence.verdict` и `evidence_files`. Дополнительные фильтры — `status` и `severity`.
- `GET /services/billing-service` возвращает объект с массивами `contracts`, `endpoints`, `outgoingCalls` и строкой `driftStatus`.
- `GET /services` возвращает массив паспортов. `GET /diagrams/c4` принимает `level=container` (по умолчанию) или `level=context` и возвращает Canvas v1.0 с полями `$schema_version`, `viewId`, `level`, `revision`, `title`, `nodes`, `edges`. Атрибуты узлов и рёбер находятся в `data`. Для демо один продукт соответствует одному сервису. Карта охватывает весь стенд.

Примеры для трёх сервисов можно вывести из корня проекта командой `python3 -c 'from defense.check import examples; import json; print(json.dumps(examples(),ensure_ascii=False,indent=2))'`.
