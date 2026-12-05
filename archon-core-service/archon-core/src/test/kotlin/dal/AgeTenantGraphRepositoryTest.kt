package dal

import com.v39a.ArchonCore
import com.v39a.contract.Container
import com.v39a.contract.ContainerKind
import com.v39a.contract.ExtractionContract
import com.v39a.contract.ExtractionContractTest
import com.v39a.contract.Product
import com.v39a.contract.Relationship
import com.v39a.contract.RelationshipKind
import com.v39a.contract.Repository
import com.v39a.dal.AgeTenantGraphRepository
import org.junit.jupiter.api.Test
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.boot.test.context.SpringBootTest
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.test.context.DynamicPropertyRegistry
import org.springframework.test.context.DynamicPropertySource
import org.testcontainers.containers.PostgreSQLContainer
import org.testcontainers.junit.jupiter.Testcontainers
import org.testcontainers.utility.DockerImageName
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue
import org.testcontainers.junit.jupiter.Container as Testcontainer

@SpringBootTest(classes = [ArchonCore::class])
@Testcontainers(disabledWithoutDocker = true)
class AgeTenantGraphRepositoryTest {
    @Autowired
    private lateinit var repository: AgeTenantGraphRepository

    @Autowired
    private lateinit var jdbcTemplate: JdbcTemplate

    @Test
    fun `ingests sample-ecommerce idempotently and finds direct external db access`() {
        val fixture = ExtractionContractTest.loadSampleEcommerceFixture()

        val firstSummary = repository.ingestJson("ecommerce", fixture)
        assertEquals("tenant_ecommerce", firstSummary.graphName)
        assertEquals("order-service", firstSummary.productKey)
        assertEquals(2, firstSummary.containersCount)
        assertEquals(8, firstSummary.externalSystemsCount)
        assertEquals(8, firstSummary.relationshipsCount)

        // Re-ingest must stay idempotent (no duplicate nodes or edges)
        repository.ingestJson("ecommerce", fixture)

        val containerCount =
            jdbcTemplate.queryForObject(
                "SELECT count(*) FROM ag_catalog.cypher('tenant_ecommerce', \$cypher\$ MATCH (c:Container) RETURN c \$cypher\$) AS (c agtype);",
                Long::class.java,
            )
        assertEquals(2L, containerCount)

        val directDbFindings = repository.findDirectExternalDbAccess("ecommerce")
        assertEquals(1, directDbFindings.size)
        val finding = directDbFindings.single()
        assertEquals("order-service/container:order-api", finding.containerKey)
        assertEquals("order-service/external:auth-db", finding.externalSystemKey)
        assertEquals("PostgreSQL/TCP", finding.technology)
        assertEquals(listOf("src/main/resources/application-prod.yaml"), finding.evidenceFiles)

        val authDbUncertainties =
            jdbcTemplate.queryForObject(
                "SELECT u FROM ag_catalog.cypher('tenant_ecommerce', \$cypher\$ MATCH (:Product)-[:REFERENCES]->(e:ExternalSystem {key: 'order-service/external:auth-db'}) RETURN e.uncertainties \$cypher\$) AS (u agtype);",
            ) { rs, _ -> rs.getString("u") }
        assertTrue(authDbUncertainties!!.contains("external_systems[4].owner"))

        val relUncertainties =
            jdbcTemplate.queryForObject(
                "SELECT u FROM ag_catalog.cypher('tenant_ecommerce', \$cypher\$ MATCH (:Container)-[r:DEPENDS_ON {id: 'rel-order-authdb'}]->(:ExternalSystem) RETURN r.uncertainties \$cypher\$) AS (u agtype);",
            ) { rs, _ -> rs.getString("u") }
        assertTrue(relUncertainties!!.contains("relationships[5].confidence"))
    }

    @Test
    fun `finds dependency cycles on synthetic cyclic contract`() {
        val cyclic =
            ExtractionContract(
                repository =
                    Repository(
                        url = "https://github.com/acme/cycle-demo",
                        commitSha = "abcdef1",
                        defaultBranch = "main",
                        scannedAt = "2026-12-01T10:00:00Z",
                    ),
                product =
                    Product(
                        slug = "cycle-demo",
                        name = "Cycle Demo",
                        teamSlug = "platform-team",
                        teamName = "Platform Team",
                        evidenceFiles = listOf("README.md"),
                    ),
                containers =
                    listOf(
                        Container("svc-a", "Service A", ContainerKind.SERVICE, evidenceFiles = listOf("A.kt")),
                        Container("svc-b", "Service B", ContainerKind.SERVICE, evidenceFiles = listOf("B.kt")),
                        Container("svc-c", "Service C", ContainerKind.SERVICE, evidenceFiles = listOf("C.kt")),
                    ),
                relationships =
                    listOf(
                        Relationship(
                            id = "a-to-b",
                            source = "container:svc-a",
                            target = "container:svc-b",
                            label = "calls B",
                            kind = RelationshipKind.API_CALL,
                            evidenceFiles = listOf("A.kt"),
                        ),
                        Relationship(
                            id = "b-to-c",
                            source = "container:svc-b",
                            target = "container:svc-c",
                            label = "calls C",
                            kind = RelationshipKind.API_CALL,
                            evidenceFiles = listOf("B.kt"),
                        ),
                        Relationship(
                            id = "c-to-a",
                            source = "container:svc-c",
                            target = "container:svc-a",
                            label = "calls A",
                            kind = RelationshipKind.API_CALL,
                            evidenceFiles = listOf("C.kt"),
                        ),
                    ),
            )

        repository.ingest("cycle_test", cyclic)

        val cycles = repository.findContainerCycles("cycle_test")
        assertTrue(cycles.isNotEmpty(), "Expected at least one cycle path")
        assertTrue(
            cycles.any { path ->
                path.first() == path.last() &&
                    path.contains("cycle-demo/container:svc-a") &&
                    path.contains("cycle-demo/container:svc-b") &&
                    path.contains("cycle-demo/container:svc-c")
            },
        )
    }

    @Test
    fun `isolates tenant graphs and rolls back on failure`() {
        val fixture = ExtractionContractTest.loadSampleEcommerceFixture()
        repository.ingestJson("tenant_alpha", fixture)

        val betaFindings =
            runCatching {
                repository.ensureGraphExists("tenant_beta")
                repository.findDirectExternalDbAccess("tenant_beta")
            }.getOrThrow()
        assertEquals(emptyList(), betaFindings)

        val base = ExtractionContract.fromJson(fixture)
        val invalid =
            base.copy(
                relationships =
                    base.relationships +
                        Relationship(
                            source = "container:order-api",
                            target = "container:missing",
                            label = "broken",
                            kind = RelationshipKind.API_CALL,
                            evidenceFiles = listOf("Order.kt"),
                        ),
            )
        assertFailsWith<IllegalArgumentException> {
            repository.ingest("tenant_gamma", invalid)
        }
        val gammaExists =
            jdbcTemplate.queryForObject(
                "SELECT count(*) FROM ag_catalog.ag_graph WHERE name = 'tenant_gamma';",
                Long::class.java,
            )
        assertEquals(0L, gammaExists)
    }

    companion object {
        private val ageImage: DockerImageName =
            DockerImageName
                .parse(System.getenv("ARCHON_AGE_IMAGE") ?: "apache/age:release_PG16_1.5.0")
                .asCompatibleSubstituteFor("postgres")

        @Testcontainer
        val postgres: PostgreSQLContainer<*> =
            PostgreSQLContainer(ageImage)
                .withDatabaseName("archon")
                .withUsername("postgres")
                .withPassword("postgres")
                .withCommand("postgres", "-c", "shared_preload_libraries=age")

        @JvmStatic
        @DynamicPropertySource
        fun registerDatasource(registry: DynamicPropertyRegistry) {
            registry.add("spring.datasource.url", postgres::getJdbcUrl)
            registry.add("spring.datasource.username", postgres::getUsername)
            registry.add("spring.datasource.password", postgres::getPassword)
            registry.add("spring.sql.init.mode") { "always" }
        }
    }
}
