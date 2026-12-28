package com.v39a.contract

import kotlinx.serialization.ExperimentalSerializationApi
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import java.net.URI
import java.time.OffsetDateTime

private val SLUG_REGEX = Regex("^[a-z0-9][a-z0-9-]{0,63}$")
private val ENTITY_REF_REGEX = Regex("^(product|container|external):([a-z0-9][a-z0-9-]*)$")
private val DOT_PATH_REGEX = Regex("^[a-z][a-z0-9_]*(\\.[a-z0-9_]+|\\[\\d+\\])*$")
private val COMMIT_SHA_REGEX = Regex("^[a-f0-9]{7,40}$")
private val SCHEMA_VERSION_REGEX = Regex("^\\d+\\.\\d+$")

/** Canonical kotlinx.serialization Json configuration for Extraction Contract v1.0. */
@OptIn(ExperimentalSerializationApi::class)
val ContractJson: Json =
    Json {
        ignoreUnknownKeys = false
        explicitNulls = false
        encodeDefaults = true
    }

@JvmInline
value class Slug(val value: String) {
    init {
        require(SLUG_REGEX.matches(value)) {
            "Invalid slug '$value': must match ${SLUG_REGEX.pattern}"
        }
    }
}

@JvmInline
value class DotPath(val value: String) {
    init {
        require(DOT_PATH_REGEX.matches(value)) {
            "Invalid dot-path '$value': must match ${DOT_PATH_REGEX.pattern}"
        }
    }
}

@JvmInline
value class Confidence(val value: Double) {
    init {
        require(!value.isNaN() && value in 0.0..1.0) {
            "Invalid confidence $value: must be in 0.0..1.0"
        }
    }
}

/** Typed reference to a graph entity within a product contract (`product:`, `container:`, `external:`). */
sealed interface EntityRef {
    val slug: String
    val raw: String
    val nodeLabel: String

    fun toGraphKey(productSlug: String): String

    data class ProductRef(override val slug: String) : EntityRef {
        override val raw: String get() = "product:$slug"
        override val nodeLabel: String get() = "Product"

        override fun toGraphKey(productSlug: String): String = slug
    }

    data class ContainerRef(override val slug: String) : EntityRef {
        override val raw: String get() = "container:$slug"
        override val nodeLabel: String get() = "Container"

        override fun toGraphKey(productSlug: String): String = "$productSlug/container:$slug"
    }

    data class ExternalRef(override val slug: String) : EntityRef {
        override val raw: String get() = "external:$slug"
        override val nodeLabel: String get() = "ExternalSystem"

        override fun toGraphKey(productSlug: String): String = "$productSlug/external:$slug"
    }

    companion object {
        fun parse(raw: String): EntityRef {
            val match = ENTITY_REF_REGEX.matchEntire(raw)
                ?: throw IllegalArgumentException(
                    "Invalid EntityRef '$raw': must match ${ENTITY_REF_REGEX.pattern}",
                )
            val prefix = match.groupValues[1]
            val slug = match.groupValues[2]
            return when (prefix) {
                "product" -> ProductRef(slug)
                "container" -> ContainerRef(slug)
                "external" -> ExternalRef(slug)
                else -> error("Unexpected EntityRef prefix '$prefix'")
            }
        }
    }
}

private fun requireSlug(value: String, field: String) {
    require(SLUG_REGEX.matches(value)) {
        "Invalid $field '$value': must match ${SLUG_REGEX.pattern}"
    }
}

private fun requireEvidenceFiles(files: List<String>, field: String, minItems: Int = 1) {
    require(files.size >= minItems) {
        "$field must contain at least $minItems item(s)"
    }
    files.forEachIndexed { idx, item ->
        require(item.isNotEmpty()) { "$field[$idx] must be non-empty" }
    }
}

private fun requireUniqueTags(tags: List<String>, field: String) {
    require(tags.size == tags.toSet().size) { "$field must contain unique items" }
}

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
) {
    init {
        require(SCHEMA_VERSION_REGEX.matches(schemaVersion) && schemaVersion == "1.0") {
            "Unsupported \$schema_version '$schemaVersion': expected '1.0'"
        }
    }

    companion object {
        fun fromJson(rawJson: String): ExtractionContract = ContractJson.decodeFromString(rawJson)
    }

    fun toJson(): String = ContractJson.encodeToString(this)
}

@Serializable
data class Repository(
    val url: String,
    @SerialName("commit_sha") val commitSha: String,
    @SerialName("default_branch") val defaultBranch: String,
    @SerialName("primary_language") val primaryLanguage: String? = null,
    @SerialName("scanned_at") val scannedAt: String,
) {
    init {
        require(url.isNotBlank()) { "repository.url must not be blank" }
        val parsedUri = runCatching { URI.create(url) }.getOrNull()
        require(parsedUri != null && !parsedUri.scheme.isNullOrBlank()) {
            "repository.url '$url' must be a valid URI"
        }
        require(COMMIT_SHA_REGEX.matches(commitSha)) {
            "repository.commit_sha '$commitSha' must match ${COMMIT_SHA_REGEX.pattern}"
        }
        runCatching { OffsetDateTime.parse(scannedAt) }.getOrElse {
            throw IllegalArgumentException("repository.scanned_at '$scannedAt' must be ISO-8601 date-time", it)
        }
    }
}

@Serializable
data class Product(
    val slug: String,
    val name: String,
    @SerialName("team_slug") val teamSlug: String,
    @SerialName("team_name") val teamName: String,
    @SerialName("business_description") val businessDescription: String? = null,
    @SerialName("tech_description") val techDescription: String? = null,
    val tags: List<String> = emptyList(),
    @SerialName("evidence_files") val evidenceFiles: List<String>,
) {
    init {
        requireSlug(slug, "product.slug")
        require(name.isNotEmpty()) { "product.name must not be empty" }
        requireSlug(teamSlug, "product.team_slug")
        require(teamName.isNotEmpty()) { "product.team_name must not be empty" }
        requireUniqueTags(tags, "product.tags")
        requireEvidenceFiles(evidenceFiles, "product.evidence_files")
    }
}

@Serializable
data class Container(
    val slug: String,
    val name: String,
    val kind: ContainerKind,
    val technology: String? = null,
    val description: String? = null,
    @SerialName("evidence_files") val evidenceFiles: List<String>,
) {
    init {
        requireSlug(slug, "container.slug")
        require(name.isNotEmpty()) { "container.name must not be empty" }
        requireEvidenceFiles(evidenceFiles, "container.evidence_files")
    }
}

@Serializable
data class ExternalSystem(
    val slug: String,
    val name: String,
    val scope: Scope,
    val description: String? = null,
    val owner: String? = null,
    val tags: List<String> = emptyList(),
    @SerialName("evidence_files") val evidenceFiles: List<String>,
) {
    init {
        requireSlug(slug, "external_system.slug")
        require(name.isNotEmpty()) { "external_system.name must not be empty" }
        requireUniqueTags(tags, "external_system.tags")
        requireEvidenceFiles(evidenceFiles, "external_system.evidence_files")
    }
}

@Serializable
data class Relationship(
    val id: String? = null,
    val source: String,
    val target: String,
    val label: String,
    val technology: String? = null,
    val kind: RelationshipKind,
    val direction: Direction = Direction.OUTBOUND,
    @SerialName("inferred_from") val inferredFrom: List<String> = emptyList(),
    val confidence: Double? = null,
    @SerialName("evidence_files") val evidenceFiles: List<String>,
) {
    init {
        id?.let { requireSlug(it, "relationship.id") }
        EntityRef.parse(source)
        EntityRef.parse(target)
        require(label.isNotEmpty()) { "relationship.label must not be empty" }
        inferredFrom.forEach { requireSlug(it, "relationship.inferred_from") }
        confidence?.let { Confidence(it) }
        requireEvidenceFiles(evidenceFiles, "relationship.evidence_files")
    }

    fun sourceRef(): EntityRef = EntityRef.parse(source)

    fun targetRef(): EntityRef = EntityRef.parse(target)
}

@Serializable
data class Flow(
    val slug: String,
    val name: String,
    val description: String? = null,
    val steps: List<FlowStep>,
    @SerialName("evidence_files") val evidenceFiles: List<String>,
) {
    init {
        requireSlug(slug, "flow.slug")
        require(name.isNotEmpty()) { "flow.name must not be empty" }
        require(steps.isNotEmpty()) { "flow.steps must contain at least 1 step" }
        requireEvidenceFiles(evidenceFiles, "flow.evidence_files")
    }
}

@Serializable
data class FlowStep(
    val order: Int,
    @SerialName("from") val fromRef: String,
    val to: String,
    val action: String,
    @SerialName("parallel_group") val parallelGroup: Int? = null,
    @SerialName("evidence_files") val evidenceFiles: List<String> = emptyList(),
) {
    init {
        require(order >= 1) { "flow_step.order must be >= 1" }
        EntityRef.parse(fromRef)
        EntityRef.parse(to)
        require(action.isNotEmpty()) { "flow_step.action must not be empty" }
        parallelGroup?.let { require(it >= 1) { "flow_step.parallel_group must be >= 1" } }
        requireEvidenceFiles(evidenceFiles, "flow_step.evidence_files", minItems = 0)
    }
}

@Serializable
data class Uncertainty(
    val field: String,
    val reason: String,
    val confidence: Double,
) {
    init {
        DotPath(field)
        require(reason.isNotEmpty()) { "uncertainty.reason must not be empty" }
        Confidence(confidence)
    }
}

@Serializable
enum class ContainerKind {
    @SerialName("service")
    SERVICE,

    @SerialName("database")
    DATABASE,

    @SerialName("cache")
    CACHE,

    @SerialName("queue")
    QUEUE,

    @SerialName("storage")
    STORAGE,

    @SerialName("job")
    JOB,

    @SerialName("other")
    OTHER,
}

@Serializable
enum class Scope {
    @SerialName("internal")
    INTERNAL,

    @SerialName("external")
    EXTERNAL,
}

@Serializable
enum class RelationshipKind {
    @SerialName("api_call")
    API_CALL,

    @SerialName("data")
    DATA,

    @SerialName("event")
    EVENT,

    @SerialName("sync")
    SYNC,

    @SerialName("async")
    ASYNC,

    @SerialName("other")
    OTHER,
}

@Serializable
enum class Direction {
    @SerialName("outbound")
    OUTBOUND,

    @SerialName("inbound")
    INBOUND,
}
