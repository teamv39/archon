package com.v39a.dal

import com.v39a.contract.ExtractionContract
import com.v39a.contract.ExtractionContractTest
import com.v39a.contract.Relationship
import com.v39a.contract.RelationshipKind
import com.v39a.contract.Uncertainty
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNull
import kotlin.test.assertTrue

class GraphModelMapperTest {
    @Test
    fun `maps sample-ecommerce with composite keys and resolved uncertainties`() {
        val contract = ExtractionContract.fromJson(ExtractionContractTest.loadSampleEcommerceFixture())
        val plan = GraphModelMapper.map(contract)

        assertEquals("order-service", plan.product.key)
        assertEquals(listOf("order-service/container:order-api", "order-service/container:order-db"), plan.containers.map { it.key })

        val authDb = plan.externalSystems.first { it.slug == "auth-db" }
        assertEquals("order-service/external:auth-db", authDb.key)
        assertEquals(1, authDb.uncertainties.size)
        assertEquals("external_systems[4].owner", authDb.uncertainties[0].field)
        assertEquals(0.6, authDb.uncertainties[0].confidence)

        val directDbEdge = plan.dependsOnEdges[5]
        assertEquals("rel-order-authdb", directDbEdge.id)
        assertEquals("Container", directDbEdge.sourceLabel)
        assertEquals("order-service/container:order-api", directDbEdge.sourceKey)
        assertEquals("ExternalSystem", directDbEdge.targetLabel)
        assertEquals("order-service/external:auth-db", directDbEdge.targetKey)
        assertEquals("data", directDbEdge.kind)
        assertEquals(1, directDbEdge.uncertainties.size)
        assertEquals("relationships[5].confidence", directDbEdge.uncertainties[0].field)
        assertEquals(0.55, directDbEdge.uncertainties[0].confidence)
    }

    @Test
    fun `skips flow uncertainties, attaches product uncertainties, and uses positional edge id fallback`() {
        val base = ExtractionContract.fromJson(ExtractionContractTest.loadSampleEcommerceFixture())
        val modified =
            base.copy(
                relationships =
                    listOf(
                        Relationship(
                            id = null,
                            source = "container:order-api",
                            target = "container:order-db",
                            label = "reads/writes",
                            kind = RelationshipKind.DATA,
                            evidenceFiles = listOf("V1__init.sql"),
                        ),
                    ),
                uncertainties =
                    listOf(
                        Uncertainty("product.team_name", "Assumed from CODEOWNERS", 0.7),
                        Uncertainty("flows[0].steps[1].to", "Flow uncertainty must be skipped", 0.5),
                        Uncertainty("relationships[0].label", "Positional edge uncertainty", 0.65),
                    ),
            )

        val plan = GraphModelMapper.map(modified)
        assertEquals(1, plan.product.uncertainties.size)
        assertEquals("product.team_name", plan.product.uncertainties[0].field)
        assertEquals("relationships[0]", plan.dependsOnEdges[0].id)
        assertEquals(1, plan.dependsOnEdges[0].uncertainties.size)
        assertEquals("relationships[0].label", plan.dependsOnEdges[0].uncertainties[0].field)
    }

    @Test
    fun `rejects relationship referencing undeclared entity`() {
        val base = ExtractionContract.fromJson(ExtractionContractTest.loadSampleEcommerceFixture())
        val broken =
            base.copy(
                relationships =
                    base.relationships +
                        Relationship(
                            source = "container:order-api",
                            target = "container:non-existent",
                            label = "broken link",
                            kind = RelationshipKind.API_CALL,
                            evidenceFiles = listOf("Main.kt"),
                        ),
            )

        val ex = assertFailsWith<IllegalArgumentException> { GraphModelMapper.map(broken) }
        assertTrue(ex.message!!.contains("non-existent"))
    }

    @Test
    fun `parses agtype scalars, lists, and path vertices safely`() {
        assertEquals("order-service/container:order-api", AgtypeParser.parseString("\"order-service/container:order-api\""))
        assertNull(AgtypeParser.parseString(null))
        assertNull(AgtypeParser.parseString("null"))
        assertEquals(listOf("a.kt", "b::vertex.kt"), AgtypeParser.parseStringList("[\"a.kt\", \"b::vertex.kt\"]"))

        val samplePathNodes =
            """[{"id": 1, "label": "Container", "properties": {"key": "p/container:a"}}::vertex, {"id": 2, "label": "Container", "properties": {"key": "p/container:b"}}::vertex, {"id": 1, "label": "Container", "properties": {"key": "p/container:a"}}::vertex]"""
        assertEquals(
            listOf("p/container:a", "p/container:b", "p/container:a"),
            AgtypeParser.parsePathNodeKeys(samplePathNodes),
        )
    }
}
