package com.v39a.dal

import com.v39a.contract.ExtractionContract
import com.v39a.contract.Uncertainty
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject

private val UNCERTAINTY_INDEX_REGEX = Regex("^(containers|external_systems|relationships)\\[(\\d+)](?:\\..*)?$")

data class UncertaintyEntry(
    val field: String,
    val reason: String,
    val confidence: Double,
) {
    fun toJsonElement(): JsonObject =
        buildJsonObject {
            put("field", JsonPrimitive(field))
            put("reason", JsonPrimitive(reason))
            put("confidence", JsonPrimitive(confidence))
        }
}

data class RepositoryRecord(
    val url: String,
    val commitSha: String,
    val defaultBranch: String,
    val primaryLanguage: String?,
    val scannedAt: String,
)

data class ProductRecord(
    val key: String,
    val slug: String,
    val name: String,
    val teamSlug: String,
    val teamName: String,
    val businessDescription: String?,
    val techDescription: String?,
    val tags: List<String>,
    val evidenceFiles: List<String>,
    val uncertainties: List<UncertaintyEntry>,
)

data class ContainerRecord(
    val key: String,
    val productSlug: String,
    val slug: String,
    val name: String,
    val kind: String,
    val technology: String?,
    val description: String?,
    val evidenceFiles: List<String>,
    val uncertainties: List<UncertaintyEntry>,
)

data class ExternalSystemRecord(
    val key: String,
    val productSlug: String,
    val slug: String,
    val name: String,
    val scope: String,
    val owner: String?,
    val description: String?,
    val tags: List<String>,
    val evidenceFiles: List<String>,
    val uncertainties: List<UncertaintyEntry>,
)

data class DependsOnRecord(
    val id: String,
    val sourceLabel: String,
    val sourceKey: String,
    val targetLabel: String,
    val targetKey: String,
    val kind: String,
    val label: String,
    val technology: String?,
    val direction: String,
    val confidence: Double?,
    val inferredFrom: List<String>,
    val evidenceFiles: List<String>,
    val uncertainties: List<UncertaintyEntry>,
)

data class GraphIngestionPlan(
    val repository: RepositoryRecord,
    val product: ProductRecord,
    val containers: List<ContainerRecord>,
    val externalSystems: List<ExternalSystemRecord>,
    val dependsOnEdges: List<DependsOnRecord>,
)

/**
 * Pure mapper from [ExtractionContract] to the target Knowledge Graph model (`data-model.md`).
 *
 * Resolves composite node keys (`<product_slug>/container:<slug>`, `<product_slug>/external:<slug>`),
 * positional relationship IDs (`relationships[<i>]`), and index-based `uncertainties[]` pointers.
 */
object GraphModelMapper {
    fun map(contract: ExtractionContract): GraphIngestionPlan {
        val productSlug = contract.product.slug
        val declaredKeys =
            buildSet {
                add("Product:$productSlug")
                contract.containers.forEach { add("Container:$productSlug/container:${it.slug}") }
                contract.externalSystems.forEach { add("ExternalSystem:$productSlug/external:${it.slug}") }
            }

        val productUncertainties = mutableListOf<UncertaintyEntry>()
        val containerUncertainties = mutableMapOf<Int, MutableList<UncertaintyEntry>>()
        val externalUncertainties = mutableMapOf<Int, MutableList<UncertaintyEntry>>()
        val relUncertainties = mutableMapOf<Int, MutableList<UncertaintyEntry>>()

        contract.uncertainties.forEach { u ->
            assignUncertainty(
                uncertainty = u,
                containersCount = contract.containers.size,
                externalsCount = contract.externalSystems.size,
                relationshipsCount = contract.relationships.size,
                productBucket = productUncertainties,
                containerBuckets = containerUncertainties,
                externalBuckets = externalUncertainties,
                relBuckets = relUncertainties,
            )
        }

        val repository =
            RepositoryRecord(
                url = contract.repository.url,
                commitSha = contract.repository.commitSha,
                defaultBranch = contract.repository.defaultBranch,
                primaryLanguage = contract.repository.primaryLanguage,
                scannedAt = contract.repository.scannedAt,
            )

        val product =
            ProductRecord(
                key = productSlug,
                slug = productSlug,
                name = contract.product.name,
                teamSlug = contract.product.teamSlug,
                teamName = contract.product.teamName,
                businessDescription = contract.product.businessDescription,
                techDescription = contract.product.techDescription,
                tags = contract.product.tags,
                evidenceFiles = contract.product.evidenceFiles,
                uncertainties = productUncertainties,
            )

        val containers =
            contract.containers.mapIndexed { idx, c ->
                ContainerRecord(
                    key = "$productSlug/container:${c.slug}",
                    productSlug = productSlug,
                    slug = c.slug,
                    name = c.name,
                    kind = c.kind.name.lowercase(),
                    technology = c.technology,
                    description = c.description,
                    evidenceFiles = c.evidenceFiles,
                    uncertainties = containerUncertainties[idx].orEmpty(),
                )
            }

        val externals =
            contract.externalSystems.mapIndexed { idx, e ->
                ExternalSystemRecord(
                    key = "$productSlug/external:${e.slug}",
                    productSlug = productSlug,
                    slug = e.slug,
                    name = e.name,
                    scope = e.scope.name.lowercase(),
                    owner = e.owner,
                    description = e.description,
                    tags = e.tags,
                    evidenceFiles = e.evidenceFiles,
                    uncertainties = externalUncertainties[idx].orEmpty(),
                )
            }

        val edges =
            contract.relationships.mapIndexed { idx, rel ->
                val srcRef = rel.sourceRef()
                val dstRef = rel.targetRef()
                val srcKey = srcRef.toGraphKey(productSlug)
                val dstKey = dstRef.toGraphKey(productSlug)
                require("${srcRef.nodeLabel}:$srcKey" in declaredKeys) {
                    "Relationship[$idx] source '${rel.source}' is not declared in contract '$productSlug'"
                }
                require("${dstRef.nodeLabel}:$dstKey" in declaredKeys) {
                    "Relationship[$idx] target '${rel.target}' is not declared in contract '$productSlug'"
                }
                DependsOnRecord(
                    id = rel.id ?: "relationships[$idx]",
                    sourceLabel = srcRef.nodeLabel,
                    sourceKey = srcKey,
                    targetLabel = dstRef.nodeLabel,
                    targetKey = dstKey,
                    kind = rel.kind.name.lowercase(),
                    label = rel.label,
                    technology = rel.technology,
                    direction = rel.direction.name.lowercase(),
                    confidence = rel.confidence,
                    inferredFrom = rel.inferredFrom,
                    evidenceFiles = rel.evidenceFiles,
                    uncertainties = relUncertainties[idx].orEmpty(),
                )
            }

        return GraphIngestionPlan(
            repository = repository,
            product = product,
            containers = containers,
            externalSystems = externals,
            dependsOnEdges = edges,
        )
    }

    private fun assignUncertainty(
        uncertainty: Uncertainty,
        containersCount: Int,
        externalsCount: Int,
        relationshipsCount: Int,
        productBucket: MutableList<UncertaintyEntry>,
        containerBuckets: MutableMap<Int, MutableList<UncertaintyEntry>>,
        externalBuckets: MutableMap<Int, MutableList<UncertaintyEntry>>,
        relBuckets: MutableMap<Int, MutableList<UncertaintyEntry>>,
    ) {
        val field = uncertainty.field
        val entry = UncertaintyEntry(field = field, reason = uncertainty.reason, confidence = uncertainty.confidence)

        if (field == "product" || field.startsWith("product.")) {
            productBucket.add(entry)
            return
        }

        val match = UNCERTAINTY_INDEX_REGEX.matchEntire(field) ?: return
        val section = match.groupValues[1]
        val index = match.groupValues[2].toIntOrNull() ?: return

        when (section) {
            "containers" -> {
                if (index in 0 until containersCount) {
                    containerBuckets.getOrPut(index) { mutableListOf() }.add(entry)
                }
            }

            "external_systems" -> {
                if (index in 0 until externalsCount) {
                    externalBuckets.getOrPut(index) { mutableListOf() }.add(entry)
                }
            }

            "relationships" -> {
                if (index in 0 until relationshipsCount) {
                    relBuckets.getOrPut(index) { mutableListOf() }.add(entry)
                }
            }
        }
    }
}

internal fun Map<String, Any?>.toAgtypeParamsJson(): String = JsonObject(mapValues { (_, v) -> v.toJsonElement() }).toString()

private fun Any?.toJsonElement(): JsonElement =
    when (this) {
        null -> JsonNull
        is JsonElement -> this
        is String -> JsonPrimitive(this)
        is Number -> JsonPrimitive(this)
        is Boolean -> JsonPrimitive(this)
        is UncertaintyEntry -> toJsonElement()
        is List<*> -> JsonArray(map { it.toJsonElement() })
        is Map<*, *> -> JsonObject(entries.associate { (k, v) -> k.toString() to v.toJsonElement() })
        else -> JsonPrimitive(toString())
    }
