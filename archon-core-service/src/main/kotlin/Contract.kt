import kotlinx.serialization.*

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
