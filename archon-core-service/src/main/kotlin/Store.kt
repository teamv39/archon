import java.sql.Connection
import java.sql.DriverManager
import kotlinx.serialization.encodeToString

class Store(private val url: String) {
    private fun <T> transaction(block: Connection.() -> T): T =
        DriverManager.getConnection(url, "postgres", System.getenv("DB_PASSWORD") ?: "defense").use { db ->
            db.autoCommit = false
            try {
                db.createStatement().use { it.execute("SET search_path = ag_catalog, public") }
                val value = db.block()
                db.commit()
                value
            } catch (e: Exception) {
                db.rollback()
                throw e
            }
        }

    init {
        transaction {
            createStatement().use {
                it.execute("CREATE EXTENSION IF NOT EXISTS age")
                it.execute("CREATE TABLE IF NOT EXISTS public.snapshots (slug text PRIMARY KEY, payload jsonb NOT NULL)")
                it.execute("CREATE TABLE IF NOT EXISTS public.edge_facts (idx integer PRIMARY KEY, payload jsonb NOT NULL)")
                if (!it.executeQuery("SELECT 1 FROM ag_graph WHERE name='tenant_demo'").next()) {
                    it.execute("SELECT create_graph('tenant_demo')")
                    it.execute("SELECT create_vlabel('tenant_demo','Service')")
                    it.execute("SELECT create_elabel('tenant_demo','RESOLVES_TO')")
                }
            }
        }
    }

    private fun Connection.inputs() = createStatement().use { stmt ->
        stmt.executeQuery("SELECT payload FROM public.snapshots ORDER BY slug").use { rows ->
            buildList<Input> {
                while (rows.next()) add(json.decodeFromString<Input>(rows.getString(1)))
            }
        }
    }

    private fun Connection.writeGraph(query: String) {
        createStatement().use { it.execute("SELECT * FROM cypher('tenant_demo', $$ $query $$) AS (v agtype)") }
    }

    fun ingest(input: Input) = transaction {
        createStatement().use { it.execute("LOCK TABLE public.snapshots IN EXCLUSIVE MODE") }
        prepareStatement("INSERT INTO public.snapshots VALUES (?, ?::jsonb) ON CONFLICT(slug) DO UPDATE SET payload=excluded.payload").use {
            it.setString(1, input.id)
            it.setString(2, json.encodeToString(input))
            it.executeUpdate()
        }
        val inputs = inputs()
        // Only validated slugs and integer indexes enter Cypher. Source text stays in JSONB.
        require(inputs.all { it.id.matches(Regex("[a-z0-9][a-z0-9-]{0,63}")) })
        writeGraph("MATCH (n:Service) DETACH DELETE n")
        inputs.forEach { writeGraph("CREATE (:Service {slug:'${it.id}'})") }
        createStatement().use { it.executeUpdate("DELETE FROM public.edge_facts") }
        resolve(inputs).forEachIndexed { index, edge ->
            prepareStatement("INSERT INTO public.edge_facts VALUES (?, ?::jsonb)").use {
                it.setInt(1, index)
                it.setString(2, json.encodeToString(edge))
                it.executeUpdate()
            }
            writeGraph("MATCH (a:Service {slug:'${edge.source}'}), (b:Service {slug:'${edge.target}'}) " +
                "CREATE (a)-[:RESOLVES_TO {idx:$index}]->(b)")
        }
    }

    fun read() = transaction {
        createStatement().use { it.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ") }
        val inputs = inputs()
        val facts = createStatement().use { stmt ->
            stmt.executeQuery("SELECT idx, payload FROM public.edge_facts").use { rows ->
                buildMap {
                    while (rows.next()) put(rows.getInt(1), json.decodeFromString<Edge>(rows.getString(2)))
                }
            }
        }
        val edges = createStatement().use { stmt ->
            stmt.executeQuery("SELECT * FROM cypher('tenant_demo', $$ MATCH (a:Service)-[e:RESOLVES_TO]->(b:Service) " +
                "RETURN a.slug,b.slug,e.idx ORDER BY e.idx $$) AS (src agtype,dst agtype,idx agtype)").use { rows ->
                buildList {
                    while (rows.next()) {
                        val edge = facts.getValue(rows.getString(3).toInt())
                        check(rows.getString(1).trim('"') == edge.source && rows.getString(2).trim('"') == edge.target)
                        add(edge)
                    }
                }
            }
        }
        Snapshot(inputs, edges)
    }
}
