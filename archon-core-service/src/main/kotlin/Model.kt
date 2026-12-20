import kotlinx.serialization.*
import kotlinx.serialization.json.*
import java.time.Instant
import java.util.UUID

val json = Json { explicitNulls = false; encodeDefaults = true }

@Serializable
data class Operation(val method: String, val path: String, val file: String, val line: Int) {
    init {
        require(method.uppercase() in setOf("GET","POST","PUT","PATCH","DELETE","HEAD","OPTIONS","TRACE"))
        require(path.startsWith("/") && path.none { it.isWhitespace() })
        require(file.isNotBlank() && line > 0)
    }
    val key get() = method.uppercase() + " " + path.trimEnd('/').ifEmpty { "/" }
    val location get() = "$file:$line"
}

@Serializable
data class Input(
    val extraction: ExtractionContract,
    val endpoints: List<Operation>,
    @SerialName("doc_mentions") val mentions: List<Operation>,
    val topics: List<String> = emptyList()
) {
    val id get() = extraction.product.slug
    init {
        Instant.parse(extraction.repository.scannedAt)
        require(topics.all { it.isNotBlank() })
        require(endpoints.distinctBy { it.key }.size == endpoints.size)
    }
}

@Serializable
data class Edge(val source: String, val target: String, val label: String,
                val protocol: String, val evidence_files: List<String>,
                val kind: RelationshipKind = RelationshipKind.API_CALL)

fun resolve(inputs: List<Input>): List<Edge> {
    val products = inputs.associateBy { it.id }
    return inputs.flatMap { input ->
        input.extraction.relationships.mapNotNull { r ->
            val local = r.source == "product:${input.id}" ||
                input.extraction.containers.any { r.source == "container:${it.slug}" }
            if (!local || r.direction != Direction.OUTBOUND) return@mapNotNull null
            val target = products[r.target.substringAfter(':')] ?: return@mapNotNull null
            if (target.id == input.id || r.target.startsWith("container:")) return@mapNotNull null
            val label = r.label.trim()
            val key = when (r.kind) {
                RelationshipKind.API_CALL -> {
                    val parts = label.split(Regex("\\s+"), limit = 2)
                    if (parts.size != 2) return@mapNotNull null
                    val operation = parts.first().uppercase() + " " + parts.last().trimEnd('/').ifEmpty { "/" }
                    target.endpoints.singleOrNull { it.key == operation }?.key
                }
                RelationshipKind.EVENT -> target.topics.singleOrNull { it == label }
                else -> null
            } ?: return@mapNotNull null
            Edge(input.id, target.id, key, r.technology ?: if (r.kind == RelationshipKind.EVENT) "Kafka" else "HTTP", r.evidenceFiles, r.kind)
        }
    }.distinct()
}

@Serializable
data class Impact(val product: String, val path: List<String>, val evidence_files: List<String>)

fun dependents(root: String, depth: Int, edges: List<Edge>): List<Impact> {
    require(depth in 1..5)
    val incoming = edges.groupBy { it.target }
    val seen = mutableSetOf(root)
    val queue = ArrayDeque(listOf(Impact(root, listOf(root), emptyList())))
    val result = mutableListOf<Impact>()
    while (queue.isNotEmpty()) {
        val item = queue.removeFirst()
        if (item.path.size > depth) continue
        for ((caller, calls) in incoming[item.product].orEmpty().groupBy { it.source }.toSortedMap()) {
            if (!seen.add(caller)) continue
            val next = Impact(caller, listOf(caller) + item.path,
                (calls.flatMap { it.evidence_files } + item.evidence_files).distinct())
            queue.add(next)
            result.add(next)
        }
    }
    return result
}

fun Input.findings(): List<JsonObject> {
    val api = endpoints.associateBy { it.key }
    val docs = mentions.associateBy { it.key }
    return ((api.keys - docs.keys) + (docs.keys - api.keys)).sorted().map { key ->
        val op = api[key] ?: docs.getValue(key)
        val missingDoc = key in api
        val reason = if (missingDoc) "Операция есть в OpenAPI, но не упоминается в документации."
            else "Документация ссылается на операцию, которой нет в OpenAPI."
        buildJsonObject {
            put("id", UUID.nameUUIDFromBytes("$id:$key:$missingDoc".toByteArray()).toString())
            put("serviceId", id)
            put("title", if (missingDoc) "Не описан $key" else "Устаревшая ссылка на $key")
            put("category", "API_DRIFT")
            put("severity", "HIGH")
            put("status", "NEW")
            put("createdAt", extraction.repository.scannedAt)
            putJsonObject("evidence") {
                put("verdict", reason)
                if (missingDoc) {
                    put("codeFile", op.file)
                    put("codeLines", op.line.toString())
                    put("codeSnippet", key)
                } else {
                    put("docFile", op.location)
                    put("docQuote", key)
                }
            }
            put("evidence_files", json.encodeToJsonElement(listOf(op.location)))
        }
    }
}

data class Snapshot(val inputs: List<Input>, val edges: List<Edge>) {
    val findings = inputs.flatMap { it.findings() }
    private val drift = findings.map { it.getValue("serviceId").jsonPrimitive.content }.toSet()
    private fun status(id: String) = if (id in drift) "drift_detected" else "in_sync"

    fun service(input: Input) = buildJsonObject {
        val p = input.extraction.product
        val calls = edges.filter { it.source == input.id }
        put("id", input.id)
        put("name", p.name)
        put("owner", p.teamName)
        put("stack", input.extraction.repository.primaryLanguage ?: p.techDescription ?: "Не указан")
        put("description", p.businessDescription ?: p.techDescription ?: p.name)
        put("repoUrl", input.extraction.repository.url)
        put("driftStatus", status(input.id))
        put("dependenciesCount", calls.distinctBy { it.target }.size)
        put("endpoints", json.encodeToJsonElement(input.endpoints.map { it.key }))
        put("brokerTopics", json.encodeToJsonElement(input.topics))
        put("databases", json.encodeToJsonElement(input.extraction.containers.filter { it.kind == ContainerKind.DATABASE }.map { it.name }))
        putJsonArray("outgoingCalls") {
            calls.forEach { edge -> addJsonObject {
                put("target", edge.target)
                put("protocol", edge.protocol)
                put("contract", edge.label)
            } }
        }
        putJsonArray("contracts") {
            input.endpoints.forEach { op -> addJsonObject {
                put("service", input.id)
                put("endpoint", op.path)
                put("method", op.method.uppercase())
                put("protocol", "HTTP")
                put("description", op.location)
                put("docStatus", if (input.mentions.any { it.key == op.key }) "DOCUMENTED" else "UNDOCUMENTED")
            } }
        }
    }

    fun diagram(level: String) = buildJsonObject {
        require(level == "context" || level == "container")
        val context = level == "context"
        fun nodeId(slug: String) = if (context) "product:$slug" else "container:$slug"
        val revision = UUID.nameUUIDFromBytes(json.encodeToString(inputs).toByteArray())
        put("\$schema_version", "1.0")
        put("viewId", "tenant_demo-$level")
        put("level", level)
        put("revision", revision.toString().take(12))
        put("title", if (context) "Контекст продуктов" else "Зависимости сервисов")
        putJsonArray("nodes") {
            inputs.forEach { input -> addJsonObject {
                val product = input.extraction.product
                val ids = findings.filter { it["serviceId"] == JsonPrimitive(input.id) }.map { it.getValue("id") }
                put("id", nodeId(input.id))
                put("type", if (context) "system" else "service")
                putJsonObject("data") {
                    put("title", product.name)
                    put("role", if (context) "product" else "container")
                    if (context) put("expanded", false) else put("kind", "service")
                    put("technology", input.extraction.repository.primaryLanguage)
                    put("description", product.businessDescription ?: product.techDescription)
                    put("owner", product.teamName)
                    put("evidenceFiles", json.encodeToJsonElement(product.evidenceFiles))
                    put("driftCount", ids.size)
                    put("status", status(input.id))
                    put("needsReview", false)
                    putJsonArray("reviewReasons") {}
                    put("findingIds", JsonArray(ids))
                }
            } }
        }
        putJsonArray("edges") {
            edges.forEachIndexed { index, edge -> addJsonObject {
                put("id", "edge-$index")
                put("source", nodeId(edge.source))
                put("target", nodeId(edge.target))
                put("type", "dependency")
                putJsonObject("data") {
                    put("label", edge.label)
                    put("protocol", edge.protocol)
                    put("kinds", json.encodeToJsonElement(listOf(edge.kind)))
                    put("isGhost", false)
                    put("confidence", JsonNull)
                    put("needsReview", false)
                    putJsonArray("reviewReasons") {}
                    put("evidenceFiles", json.encodeToJsonElement(edge.evidence_files))
                    putJsonArray("findingIds") {}
                    put("lifted", false)
                    putJsonArray("relationshipIds") {}
                }
            } }
        }
    }
}
