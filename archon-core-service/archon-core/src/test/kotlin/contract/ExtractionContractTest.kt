package com.v39a.contract

import kotlinx.serialization.SerializationException
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import java.nio.file.Files
import java.nio.file.Path
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class ExtractionContractTest {
    private val fixtureJson: String by lazy { loadSampleEcommerceFixture() }

    @Test
    fun `parses sample-ecommerce fixture and preserves all sections`() {
        val contract = ExtractionContract.fromJson(fixtureJson)

        assertEquals("1.0", contract.schemaVersion)
        assertEquals("order-service", contract.product.slug)
        assertEquals(2, contract.containers.size)
        assertEquals(8, contract.externalSystems.size)
        assertEquals(8, contract.relationships.size)
        assertEquals(2, contract.flows.size)
        assertEquals(2, contract.uncertainties.size)

        val directDbRel = contract.relationships[5]
        assertEquals("rel-order-authdb", directDbRel.id)
        assertEquals(RelationshipKind.DATA, directDbRel.kind)
        assertEquals(0.7, directDbRel.confidence)
        assertEquals(Direction.OUTBOUND, directDbRel.direction)
    }

    @Test
    fun `round-trip omits null fields and preserves defaults`() {
        val contract = ExtractionContract.fromJson(fixtureJson)
        val encoded = contract.toJson()
        val decoded = ExtractionContract.fromJson(encoded)

        assertEquals(contract, decoded)

        val root = Json.parseToJsonElement(encoded).jsonObject
        val firstRel = root["relationships"]!!.jsonArray[0].jsonObject
        assertFalse(firstRel.containsKey("confidence"), "null confidence must be omitted")
        assertEquals("outbound", (firstRel["direction"] as JsonPrimitive).content)

        val lastExternal = root["external_systems"]!!.jsonArray.last().jsonObject
        assertFalse(lastExternal.containsKey("owner"), "null owner must be omitted")
    }

    @Test
    fun `rejects invalid payloads matching schema negative cases`() {
        val base = Json.parseToJsonElement(fixtureJson).jsonObject

        // 1. Empty evidence_files at product
        val emptyEvidence =
            mutateObject(base, "product") {
                put("evidence_files", JsonArray(emptyList()))
            }
        assertFailsWith<IllegalArgumentException> {
            ExtractionContract.fromJson(emptyEvidence.toString())
        }

        // 2. Confidence > 1.0
        val invalidConfidence =
            mutateArrayItem(base, "relationships", 0) {
                put("confidence", JsonPrimitive(1.5))
            }
        assertFailsWith<IllegalArgumentException> {
            ExtractionContract.fromJson(invalidConfidence.toString())
        }

        // 3. Unknown field (additionalProperties: false)
        val unknownField =
            mutateArrayItem(base, "containers", 0) {
                put("k8s_hints", buildJsonObject { put("ns", JsonPrimitive("x")) })
            }
        assertFailsWith<SerializationException> {
            ExtractionContract.fromJson(unknownField.toString())
        }

        // 4. EntityRef with unsupported prefix component:
        val invalidRef =
            mutateArrayItem(base, "relationships", 0) {
                put("source", JsonPrimitive("component:a.b"))
            }
        assertFailsWith<IllegalArgumentException> {
            ExtractionContract.fromJson(invalidRef.toString())
        }

        // 5. Unsupported $schema_version
        val badVersion = JsonObject(base + ("\$schema_version" to JsonPrimitive("0.9")))
        assertFailsWith<IllegalArgumentException> {
            ExtractionContract.fromJson(badVersion.toString())
        }

        // 6. Invalid uncertainties.field dot-path
        val badDotPath =
            mutateArrayItem(base, "uncertainties", 0) {
                put("field", JsonPrimitive("$.product.team_name"))
            }
        assertFailsWith<IllegalArgumentException> {
            ExtractionContract.fromJson(badDotPath.toString())
        }

        // 7. Non-kebab-case slug
        val badSlug =
            mutateArrayItem(base, "containers", 0) {
                put("slug", JsonPrimitive("Order_API"))
            }
        assertFailsWith<IllegalArgumentException> {
            ExtractionContract.fromJson(badSlug.toString())
        }

        // 8. Flow with empty steps
        val emptySteps =
            mutateArrayItem(base, "flows", 0) {
                put("steps", JsonArray(emptyList()))
            }
        assertFailsWith<IllegalArgumentException> {
            ExtractionContract.fromJson(emptySteps.toString())
        }
    }

    @Test
    fun `parses EntityRef variants cleanly`() {
        val product = EntityRef.parse("product:order-service")
        assertTrue(product is EntityRef.ProductRef)
        assertEquals("order-service", product.toGraphKey("order-service"))

        val container = EntityRef.parse("container:order-api")
        assertTrue(container is EntityRef.ContainerRef)
        assertEquals("order-service/container:order-api", container.toGraphKey("order-service"))

        val external = EntityRef.parse("external:auth-db")
        assertTrue(external is EntityRef.ExternalRef)
        assertEquals("order-service/external:auth-db", external.toGraphKey("order-service"))
    }

    private fun mutateObject(
        root: JsonObject,
        key: String,
        edit: MutableMap<String, kotlinx.serialization.json.JsonElement>.() -> Unit,
    ): JsonObject {
        val target = root[key]!!.jsonObject.toMutableMap()
        target.edit()
        return JsonObject(root + (key to JsonObject(target)))
    }

    private fun mutateArrayItem(
        root: JsonObject,
        key: String,
        index: Int,
        edit: MutableMap<String, kotlinx.serialization.json.JsonElement>.() -> Unit,
    ): JsonObject {
        val items = root[key]!!.jsonArray.toMutableList()
        val target = items[index].jsonObject.toMutableMap()
        target.edit()
        items[index] = JsonObject(target)
        return JsonObject(root + (key to JsonArray(items)))
    }

    companion object {
        fun loadSampleEcommerceFixture(): String {
            val candidates =
                listOf(
                    Path.of("../../docs/architecture/contracts/fixtures/sample-ecommerce.json"),
                    Path.of("docs/architecture/contracts/fixtures/sample-ecommerce.json"),
                )
            val found =
                candidates.firstOrNull { Files.exists(it) }
                    ?: error("Could not locate sample-ecommerce.json from ${Path.of("").toAbsolutePath()}")
            return Files.readString(found)
        }
    }
}
