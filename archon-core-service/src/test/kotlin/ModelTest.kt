import kotlin.test.*

class ModelTest {
    private fun input(id: String, relationships: List<Relationship> = emptyList()) = Input(
        ExtractionContract(repository = Repository("https://example.org/$id", "abcdef0", "main", scannedAt = "2026-12-20T10:00:00Z"),
            product = Product(id, id, "v39", "v39", evidenceFiles = listOf("README.md")), relationships = relationships),
        listOf(Operation("GET","/orders/","openapi.yaml",7)), emptyList(), listOf("order.paid")
    )

    @Test fun exactMatch() {
        val call = Relationship(source="product:a",target="external:b",label="get /orders",kind=RelationshipKind.API_CALL,evidenceFiles=listOf("client.py:9"))
        val calls = listOf(call, call.copy(label="GET /orders/v2"), call.copy(label="POST /orders"),
            call.copy(kind=RelationshipKind.EVENT,label="order.paid"),call.copy(kind=RelationshipKind.EVENT,label="order"))
        assertEquals(listOf("GET /orders","order.paid"),resolve(listOf(input("a",calls),input("b"))).map { it.label })
    }

    @Test fun driftBothWays() {
        val item = input("orders")
        assertEquals(1,item.findings().size)
        val documented = item.copy(mentions=listOf(Operation("get","/orders","docs/api.md",8)))
        assertTrue(documented.findings().isEmpty())
        assertEquals(1,documented.copy(endpoints=emptyList()).findings().size)
        assertFailsWith<IllegalArgumentException> { item.endpoints.first().copy(line=0) }
    }

    @Test fun cycleAndDepth() {
        fun call(a: String,b: String) = Edge(a,b,"GET /orders","HTTP",listOf("$a.py:1"))
        val edges = listOf(call("b","a"),call("c","b"),call("a","c"))
        assertEquals(1,dependents("a",1,edges).size)
        val all = dependents("a",5,edges)
        assertEquals(2,all.size)
        assertEquals(listOf("c","b","a"),all.last().path)
        assertEquals(listOf("c.py:1","b.py:1"),all.last().evidence_files)
    }
}
