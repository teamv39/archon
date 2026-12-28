package com.v39a.dal

import com.v39a.contract.ExtractionContract
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.postgresql.util.PGobject
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.stereotype.Repository
import org.springframework.transaction.annotation.Transactional

private val TENANT_ID_REGEX = Regex("^[a-z0-9][a-z0-9_-]{0,55}$")
private val ALLOWED_NODE_LABELS = setOf("Product", "Container", "ExternalSystem")

data class IngestionSummary(
    val tenantId: String,
    val graphName: String,
    val productKey: String,
    val containersCount: Int,
    val externalSystemsCount: Int,
    val relationshipsCount: Int,
)

data class DirectDbAccessFinding(
    val containerKey: String,
    val externalSystemKey: String,
    val technology: String?,
    val evidenceFiles: List<String>,
)

@Repository
class AgeTenantGraphRepository(
    private val jdbcTemplate: JdbcTemplate,
) {
    /**
     * Parses and ingests an Extraction Contract v1.0 JSON payload into the tenant's isolated Apache AGE graph.
     * Runs inside a single database transaction so partial failures roll back cleanly.
     */
    @Transactional
    fun ingestJson(
        tenantId: String,
        rawJson: String,
    ): IngestionSummary {
        val contract = ExtractionContract.fromJson(rawJson)
        return doIngest(tenantId, contract)
    }

    /**
     * Ingests a validated [ExtractionContract] into `tenant_<tenantId>` graph transactionally.
     */
    @Transactional
    fun ingest(
        tenantId: String,
        contract: ExtractionContract,
    ): IngestionSummary = doIngest(tenantId, contract)

    fun ensureGraphExists(tenantId: String) {
        val graphName = graphNameFor(tenantId)
        jdbcTemplate.execute(
            """
            DO ${'$'}age${'$'}
            BEGIN
                IF NOT EXISTS (SELECT 1 FROM ag_catalog.ag_graph WHERE name = '$graphName') THEN
                    PERFORM ag_catalog.create_graph('$graphName');
                END IF;
            END ${'$'}age${'$'};
            """.trimIndent(),
        )
    }

    /**
     * Finds direct data access from a product container to an external system (`kind: "data"`).
     */
    fun findDirectExternalDbAccess(tenantId: String): List<DirectDbAccessFinding> {
        val graphName = graphNameFor(tenantId)
        val sql =
            """
            SELECT container_key, external_key, technology, evidence_files
            FROM ag_catalog.cypher('$graphName', ${'$'}cypher${'$'}
                MATCH (c:Container)-[r:DEPENDS_ON {kind: 'data'}]->(e:ExternalSystem)
                RETURN c.key, e.key, r.technology, r.evidence_files
            ${'$'}cypher${'$'}) AS (
                container_key agtype,
                external_key agtype,
                technology agtype,
                evidence_files agtype
            );
            """.trimIndent()
        return jdbcTemplate.query(sql) { rs, _ ->
            DirectDbAccessFinding(
                containerKey =
                    AgtypeParser.parseString(rs.getString("container_key"))
                        ?: error("container_key must not be null"),
                externalSystemKey =
                    AgtypeParser.parseString(rs.getString("external_key"))
                        ?: error("external_key must not be null"),
                technology = AgtypeParser.parseString(rs.getString("technology")),
                evidenceFiles = AgtypeParser.parseStringList(rs.getString("evidence_files")),
            )
        }
    }

    /**
     * Finds directed container dependency cycles (`DEPENDS_ON*minHops..maxHops`) and returns node keys per path.
     */
    fun findContainerCycles(
        tenantId: String,
        minHops: Int = 2,
        maxHops: Int = 5,
    ): List<List<String>> {
        require(minHops >= 1 && maxHops >= minHops && maxHops <= 10) {
            "Invalid hop range $minHops..$maxHops"
        }
        val graphName = graphNameFor(tenantId)
        val sql =
            """
            SELECT path_nodes
            FROM ag_catalog.cypher('$graphName', ${'$'}cypher${'$'}
                MATCH path = (c:Container)-[:DEPENDS_ON*$minHops..$maxHops]->(c)
                RETURN nodes(path)
            ${'$'}cypher${'$'}) AS (path_nodes agtype);
            """.trimIndent()
        return jdbcTemplate.query(sql) { rs, _ ->
            AgtypeParser.parsePathNodeKeys(rs.getString("path_nodes"))
        }
    }

    private fun doIngest(
        tenantId: String,
        contract: ExtractionContract,
    ): IngestionSummary {
        val graphName = graphNameFor(tenantId)
        val plan = GraphModelMapper.map(contract)

        ensureGraphExists(tenantId)
        upsertRepository(graphName, plan.repository)
        upsertProduct(graphName, plan.repository.url, plan.product)
        plan.containers.forEach { upsertContainer(graphName, it) }
        plan.externalSystems.forEach { upsertExternalSystem(graphName, it) }
        plan.dependsOnEdges.forEach { upsertDependsOn(graphName, it) }

        return IngestionSummary(
            tenantId = tenantId,
            graphName = graphName,
            productKey = plan.product.key,
            containersCount = plan.containers.size,
            externalSystemsCount = plan.externalSystems.size,
            relationshipsCount = plan.dependsOnEdges.size,
        )
    }

    private fun upsertRepository(
        graphName: String,
        repo: RepositoryRecord,
    ) {
        executeCypherWrite(
            graphName = graphName,
            cypher =
                """
                MERGE (r:Repository {url: ${'$'}url})
                SET r.commit_sha = ${'$'}commit_sha,
                    r.default_branch = ${'$'}default_branch,
                    r.primary_language = ${'$'}primary_language,
                    r.scanned_at = ${'$'}scanned_at
                RETURN r
                """.trimIndent(),
            params =
                mapOf(
                    "url" to repo.url,
                    "commit_sha" to repo.commitSha,
                    "default_branch" to repo.defaultBranch,
                    "primary_language" to repo.primaryLanguage,
                    "scanned_at" to repo.scannedAt,
                ),
        )
    }

    private fun upsertProduct(
        graphName: String,
        repositoryUrl: String,
        product: ProductRecord,
    ) {
        executeCypherWrite(
            graphName = graphName,
            cypher =
                """
                MATCH (r:Repository {url: ${'$'}repo_url})
                MERGE (p:Product {key: ${'$'}key})
                SET p.slug = ${'$'}slug,
                    p.name = ${'$'}name,
                    p.team_slug = ${'$'}team_slug,
                    p.team_name = ${'$'}team_name,
                    p.business_description = ${'$'}business_description,
                    p.tech_description = ${'$'}tech_description,
                    p.tags = ${'$'}tags,
                    p.evidence_files = ${'$'}evidence_files,
                    p.uncertainties = ${'$'}uncertainties
                MERGE (r)-[:CONTAINS]->(p)
                RETURN p
                """.trimIndent(),
            params =
                mapOf(
                    "repo_url" to repositoryUrl,
                    "key" to product.key,
                    "slug" to product.slug,
                    "name" to product.name,
                    "team_slug" to product.teamSlug,
                    "team_name" to product.teamName,
                    "business_description" to product.businessDescription,
                    "tech_description" to product.techDescription,
                    "tags" to product.tags,
                    "evidence_files" to product.evidenceFiles,
                    "uncertainties" to product.uncertainties,
                ),
        )
    }

    private fun upsertContainer(
        graphName: String,
        container: ContainerRecord,
    ) {
        executeCypherWrite(
            graphName = graphName,
            cypher =
                """
                MATCH (p:Product {key: ${'$'}product_slug})
                MERGE (c:Container {key: ${'$'}key})
                SET c.product_slug = ${'$'}product_slug,
                    c.slug = ${'$'}slug,
                    c.name = ${'$'}name,
                    c.kind = ${'$'}kind,
                    c.technology = ${'$'}technology,
                    c.description = ${'$'}description,
                    c.evidence_files = ${'$'}evidence_files,
                    c.uncertainties = ${'$'}uncertainties
                MERGE (p)-[:CONTAINS]->(c)
                RETURN c
                """.trimIndent(),
            params =
                mapOf(
                    "key" to container.key,
                    "product_slug" to container.productSlug,
                    "slug" to container.slug,
                    "name" to container.name,
                    "kind" to container.kind,
                    "technology" to container.technology,
                    "description" to container.description,
                    "evidence_files" to container.evidenceFiles,
                    "uncertainties" to container.uncertainties,
                ),
        )
    }

    private fun upsertExternalSystem(
        graphName: String,
        external: ExternalSystemRecord,
    ) {
        executeCypherWrite(
            graphName = graphName,
            cypher =
                """
                MATCH (p:Product {key: ${'$'}product_slug})
                MERGE (e:ExternalSystem {key: ${'$'}key})
                SET e.product_slug = ${'$'}product_slug,
                    e.slug = ${'$'}slug,
                    e.name = ${'$'}name,
                    e.scope = ${'$'}scope,
                    e.owner = ${'$'}owner,
                    e.description = ${'$'}description,
                    e.tags = ${'$'}tags,
                    e.evidence_files = ${'$'}evidence_files,
                    e.uncertainties = ${'$'}uncertainties
                MERGE (p)-[:REFERENCES]->(e)
                RETURN e
                """.trimIndent(),
            params =
                mapOf(
                    "key" to external.key,
                    "product_slug" to external.productSlug,
                    "slug" to external.slug,
                    "name" to external.name,
                    "scope" to external.scope,
                    "owner" to external.owner,
                    "description" to external.description,
                    "tags" to external.tags,
                    "evidence_files" to external.evidenceFiles,
                    "uncertainties" to external.uncertainties,
                ),
        )
    }

    private fun upsertDependsOn(
        graphName: String,
        edge: DependsOnRecord,
    ) {
        require(edge.sourceLabel in ALLOWED_NODE_LABELS) { "Unsupported source label: ${edge.sourceLabel}" }
        require(edge.targetLabel in ALLOWED_NODE_LABELS) { "Unsupported target label: ${edge.targetLabel}" }
        executeCypherWrite(
            graphName = graphName,
            cypher =
                """
                MATCH (src:${edge.sourceLabel} {key: ${'$'}source_key}), (dst:${edge.targetLabel} {key: ${'$'}target_key})
                MERGE (src)-[r:DEPENDS_ON {id: ${'$'}id}]->(dst)
                SET r.kind = ${'$'}kind,
                    r.label = ${'$'}label,
                    r.technology = ${'$'}technology,
                    r.direction = ${'$'}direction,
                    r.confidence = ${'$'}confidence,
                    r.inferred_from = ${'$'}inferred_from,
                    r.evidence_files = ${'$'}evidence_files,
                    r.uncertainties = ${'$'}uncertainties
                RETURN r
                """.trimIndent(),
            params =
                mapOf(
                    "source_key" to edge.sourceKey,
                    "target_key" to edge.targetKey,
                    "id" to edge.id,
                    "kind" to edge.kind,
                    "label" to edge.label,
                    "technology" to edge.technology,
                    "direction" to edge.direction,
                    "confidence" to edge.confidence,
                    "inferred_from" to edge.inferredFrom,
                    "evidence_files" to edge.evidenceFiles,
                    "uncertainties" to edge.uncertainties,
                ),
        )
    }

    private fun executeCypherWrite(
        graphName: String,
        cypher: String,
        params: Map<String, Any?>,
    ) {
        val sql =
            """
            SELECT * FROM ag_catalog.cypher('$graphName', ${'$'}cypher${'$'}
            $cypher
            ${'$'}cypher${'$'}, ?) AS (v agtype);
            """.trimIndent()
        val agtypeParam =
            PGobject().apply {
                type = "agtype"
                value = params.toAgtypeParamsJson()
            }
        jdbcTemplate.query(sql, { rs, _ -> rs.getString(1) }, agtypeParam)
    }

    private fun graphNameFor(tenantId: String): String {
        require(TENANT_ID_REGEX.matches(tenantId)) {
            "Invalid tenantId '$tenantId': must match ${TENANT_ID_REGEX.pattern}"
        }
        return "tenant_$tenantId"
    }
}

internal object AgtypeParser {
    private val json = Json { ignoreUnknownKeys = true }
    private val agtypeSuffixes = listOf("::vertex", "::edge", "::path", "::numeric")

    fun parseString(raw: String?): String? {
        if (raw == null) return null
        val element = json.parseToJsonElement(stripTypeAnnotations(raw))
        if (element is JsonNull) return null
        return element.jsonPrimitive.content
    }

    fun parseStringList(raw: String?): List<String> {
        if (raw == null) return emptyList()
        val element = json.parseToJsonElement(stripTypeAnnotations(raw))
        if (element is JsonNull) return emptyList()
        return element.jsonArray.map { it.jsonPrimitive.content }
    }

    fun parsePathNodeKeys(raw: String?): List<String> {
        if (raw == null) return emptyList()
        val element = json.parseToJsonElement(stripTypeAnnotations(raw))
        if (element !is JsonArray) return emptyList()
        return element.mapNotNull { vertex ->
            vertex.jsonObject["properties"]
                ?.jsonObject
                ?.get("key")
                ?.jsonPrimitive
                ?.content
        }
    }

    internal fun stripTypeAnnotations(raw: String): String {
        val sb = StringBuilder(raw.length)
        var inString = false
        var escaped = false
        var i = 0
        while (i < raw.length) {
            val ch = raw[i]
            if (inString) {
                sb.append(ch)
                if (escaped) {
                    escaped = false
                } else if (ch == '\\') {
                    escaped = true
                } else if (ch == '"') {
                    inString = false
                }
                i++
                continue
            }

            if (ch == '"') {
                inString = true
                sb.append(ch)
                i++
                continue
            }

            val matchedSuffix = agtypeSuffixes.firstOrNull { raw.startsWith(it, startIndex = i) }
            if (matchedSuffix != null) {
                i += matchedSuffix.length
            } else {
                sb.append(ch)
                i++
            }
        }
        return sb.toString()
    }
}
