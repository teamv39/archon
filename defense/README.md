# Стенд Archon для защиты

Используй соседние каталоги `archon` и `archon-portal`. В портале нужен актуальный `dev`. Команды запускай из корня `archon`. Нужны Docker Compose v2 с поддержкой `--wait`, shell и curl. Обычный `docker-compose.yml` не используется.

## Запуск

```sh
./defense/up.sh
```

Скрипт запускает PostgreSQL 16 с AGE, Kotlin/Ktor, Python с FastMCP, Fastify и React. Затем он читает три каталога в [demo-repos](../demo-repos/) и заменяет снимки одноимённых сервисов в графе `tenant_demo`. При первой сборке нужен интернет. После изменения кода добавь `--build`. С готовыми образами можно запускать без сети с флагом `--no-build`.

Портал доступен по адресу http://127.0.0.1:18081. Нажми «Вставить» и войди как `admin` с паролем `password123`. Авторизация демонстрационная. Порты привязаны к loopback. Не публикуй стенд в интернет.

## Сценарий защиты

1. В каталоге три сервиса. На карте у Billing & Payments два потребителя. Заказы вызывают `POST /api/v1/invoices`, уведомления читают событие `order.paid`. Биллинг запрашивает заказ в ответ, поэтому в графе есть цикл.
2. В инбоксе две находки. В [документации биллинга](../demo-repos/billing-service/docs/ARCHITECTURE.md) на строке 9 осталась ссылка на удалённый метод. В [OpenAPI заказов](../demo-repos/order-service/openapi.yaml) на строке 21 есть операция DELETE, которую не описали в Markdown.
3. Подключи MCP-клиент к `http://127.0.0.1:8765/mcp` по Streamable HTTP. Вызови `find_dependents` с `product=billing-service` и `depth=2`, затем `check_drift`. Для `get_service_contract` передай `service_id=billing-service` и `endpoint=/api/v1/invoices`. Фильтр сравнивает путь целиком без завершающего слеша.
4. Выполни команды по очереди. До исправления код выхода отчёта равен 1. После исправления обнови страницу инбокса, проверь пустой список и код 0. Скрипт меняет Markdown во временной копии и загружает её в ядро. Исходники остаются без изменений.

```sh
docker compose -f compose.defense.yaml exec -T ai archon-ai report --depth 2
docker compose -f compose.defense.yaml exec -T ai python /live.py fix
docker compose -f compose.defense.yaml exec -T ai archon-ai report --depth 2
```

Для возврата исходных данных или после ручных правок в `demo-repos/` повтори загрузку.

```sh
docker compose -f compose.defense.yaml exec -T ai archon-ai ingest /demo-repos --all
```

## Проверки

```sh
docker compose -f compose.defense.yaml exec -T ai python /live.py check
```

Проверка рассчитана на исходные демо-файлы. Она сравнивает ответы BFF и MCP, проверяет карту, зависимости и результат CLI на этапах с двумя, одной и нулём находок. В конце возвращает снимки из смонтированных каталогов. Старый `python3 defense/check.py check` проверяет ядро на синтетических фикстурах и заменяет эти данные. После него повтори загрузку демо-репозиториев.

[HTTP-контракты](contract.md) и [команды Python-сервиса](../archon-ai-service/README.md). Для локальной сборки ядра с JDK 21 используй `gradle -p archon-core-service test installDist`, затем `docker compose -f compose.defense.yaml -f defense/prebuilt.yaml build core`.

## Границы и остановка

Ядро хранит последний снимок каждого сервиса и пересобирает граф в транзакции. Инбокс доступен только для чтения. Проверка сравнивает метод и путь, без семантического анализа текста. Для остановки с сохранением тома выполни `docker compose -f compose.defense.yaml down`.
