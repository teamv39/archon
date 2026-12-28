# Kotlin DTO спецификация: Extraction Contract v1.0

> Спецификация типов для реализации в `archon-core-service` (ARCH-34).
> Источник истины — JSON Schema [`extraction-v1.json`](extraction-v1.json) и
> Pydantic-модели [`extraction_v1.py`](extraction_v1.py).
> Этот документ — маппинг полей на Kotlin, не самостоятельная спека.

## Общие правила

- Сериализация: kotlinx.serialization (JSON). Конфигурация:

  ```kotlin
  val ContractJson = Json {
      ignoreUnknownKeys = false  // additionalProperties: false в схеме
      explicitNulls = false      // null-поля не пишутся: в схеме id, confidence, primary_language не допускают null
      encodeDefaults = true      // direction и пустые списки пишутся явно, схема это допускает
  }
  ```

- `ignoreUnknownKeys = false`: неизвестные поля обязаны валить парсинг, это
  защита от тихих галлюцинаций экстрактора.
- **Имена полей.** В JSON ключи в snake_case, в Kotlin свойства в camelCase.
  Каждое поле из двух и более слов помечается `@SerialName("snake_case")`.
  `JsonNamingStrategy.SnakeCase` не используем: API экспериментальный, а
  явная аннотация видна в коде и ищется grep-ом.
- **Значения enum.** В JSON они в нижнем регистре (`api_call`), в Kotlin
  константы в UPPER_CASE. Каждая константа помечается `@SerialName`.
- Все строки-паттерны валидируются init-блоками или value-классами.

## Маппинг типов

| JSON Schema | Kotlin |
| :--- | :--- |
| `Slug` (pattern `^[a-z0-9][a-z0-9-]{0,63}$`) | `@JvmInline value class Slug(val value: String)` с init-проверкой |
| `EntityRef` (`product:\|container:\|external:` + slug) | `sealed interface EntityRef` с подтипами `ProductRef`, `ContainerRef`, `ExternalRef` |
| `DotPath` | `@JvmInline value class DotPath(val value: String)` |
| `Confidence` (0.0–1.0) | `@JvmInline value class Confidence(val value: Double)` с `init { require(value in 0.0..1.0) }` |
| `EvidenceFile` (minLength 1) | `String` (проверка на непустоту в init контейнера-владельца) |
| `null`-able поля | nullable-типы Kotlin (`String?`) |
| enum | Kotlin `enum class` |

## Структура DTO

```kotlin
@Serializable
data class ExtractionContract(
    @SerialName("\$schema_version") val schemaVersion: String = "1.0",
    val repository: Repository,
    val product: Product,
    val containers: List<Container> = emptyList(),
    @SerialName("external_systems") val externalSystems: List<ExternalSystem> = emptyList(),
    val relationships: List<Relationship> = emptyList(),
    val flows: List<Flow> = emptyList(),
    val uncertainties: List<Uncertainty> = emptyList(),
)

@Serializable
data class Repository(
    val url: String,
    @SerialName("commit_sha") val commitSha: String,          // pattern: ^[a-f0-9]{7,40}$
    @SerialName("default_branch") val defaultBranch: String,
    @SerialName("primary_language") val primaryLanguage: String? = null,
    @SerialName("scanned_at") val scannedAt: String,           // ISO 8601; Instant через адаптер
)

@Serializable
data class Product(
    val slug: String,            // kebab-case
    val name: String,
    @SerialName("team_slug") val teamSlug: String,
    @SerialName("team_name") val teamName: String,
    @SerialName("business_description") val businessDescription: String? = null,
    @SerialName("tech_description") val techDescription: String? = null,
    val tags: List<String> = emptyList(),
    @SerialName("evidence_files") val evidenceFiles: List<String>,  // minItems 1 — проверить в init
)

@Serializable
data class Container(
    val slug: String,
    val name: String,
    val kind: ContainerKind,
    val technology: String? = null,
    val description: String? = null,
    @SerialName("evidence_files") val evidenceFiles: List<String>,  // minItems 1
)

@Serializable
data class ExternalSystem(
    val slug: String,
    val name: String,
    val scope: Scope,
    val description: String? = null,
    val owner: String? = null,
    val tags: List<String> = emptyList(),
    @SerialName("evidence_files") val evidenceFiles: List<String>,  // minItems 1
)

@Serializable
data class Relationship(
    val id: String? = null,      // опционален, но если есть — slug-паттерн
    val source: String,          // EntityRef: парсить sealed-интерфейсом
    val target: String,
    val label: String,
    val technology: String? = null,
    val kind: RelationshipKind,
    val direction: Direction = Direction.OUTBOUND,
    @SerialName("inferred_from") val inferredFrom: List<String> = emptyList(),
    val confidence: Double? = null,   // 0.0..1.0
    @SerialName("evidence_files") val evidenceFiles: List<String>,  // minItems 1
)

@Serializable
data class Flow(
    val slug: String,
    val name: String,
    val description: String? = null,
    val steps: List<FlowStep>,        // minItems 1 — проверить в init
    @SerialName("evidence_files") val evidenceFiles: List<String>,  // minItems 1
)

@Serializable
data class FlowStep(
    val order: Int,              // >= 1
    @SerialName("from") val fromRef: String,  // EntityRef
    val to: String,              // EntityRef
    val action: String,
    @SerialName("parallel_group") val parallelGroup: Int? = null,  // >= 1 если задан
    @SerialName("evidence_files") val evidenceFiles: List<String> = emptyList(),
)

@Serializable
data class Uncertainty(
    val field: String,           // dot-path: product.team_name, flows[0].steps[2].to
    val reason: String,
    val confidence: Double,      // 0.0..1.0
)

@Serializable
enum class ContainerKind {
    @SerialName("service") SERVICE,
    @SerialName("database") DATABASE,
    @SerialName("cache") CACHE,
    @SerialName("queue") QUEUE,
    @SerialName("storage") STORAGE,
    @SerialName("job") JOB,
    @SerialName("other") OTHER,
}

@Serializable
enum class Scope {
    @SerialName("internal") INTERNAL,
    @SerialName("external") EXTERNAL,
}

@Serializable
enum class RelationshipKind {
    @SerialName("api_call") API_CALL,
    @SerialName("data") DATA,
    @SerialName("event") EVENT,
    @SerialName("sync") SYNC,
    @SerialName("async") ASYNC,
    @SerialName("other") OTHER,
}

@Serializable
enum class Direction {
    @SerialName("outbound") OUTBOUND,
    @SerialName("inbound") INBOUND,
}
```

## Отличия от схемы, о которых знать

1. **Имена**: все отличия Kotlin-имени от JSON-ключа (`$schema_version`,
   snake_case, значения enum) закрыты `@SerialName`. Без аннотации
   kotlinx.serialization ищет ключ `commitSha` и не находит `commit_sha`.
2. **`direction` не имеет дефолта в dump-режиме схемы, но имеет в Kotlin**
   (`Direction.OUTBOUND`). При обратной сериализации поле попадёт в JSON явно —
   это соответствует `"default": "outbound"` схемы и валидно.
3. **`inferredFrom`**: в v1.0 не используется (компонентного уровня нет),
   поле сохранено для forward-compatibility подъемa связей в v1.1. DAL может
   игнорировать его в v1.0.
4. **minItems-инварианты** (`evidenceFiles`, `steps`) проверяются в `init`-блоках
   data class — kotlinx.serialization не умеет minItems.
5. **`scannedAt`**: строка ISO 8601 в DTO; конвертация в `Instant` — на границе
   DAL, не в DTO.
6. **`null` не пишется** (`explicitNulls = false`). Иначе связь без `id` или
   `confidence` сериализуется как `"id": null` и не проходит схему: эти поля
   в схеме могут отсутствовать, но не могут быть `null`.

## Тест-кейс для ARCH-34

Фикстура [`fixtures/sample-ecommerce.json`](fixtures/sample-ecommerce.json)
должна:
- десериализоваться без ошибок;
- раунд-трип (сериализация обратно) проходить валидацию JSON Schema;
- негативные кейсы (пустой `evidence_files`, `confidence > 1.0`, неизвестное
  поле) — отвергаться.

Скрипт негативных кейсов: см. `validate_contract.py` в этом каталоге.
