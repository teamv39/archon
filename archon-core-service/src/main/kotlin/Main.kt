import com.networknt.schema.*
import com.fasterxml.jackson.databind.ObjectMapper
import io.ktor.http.*
import io.ktor.server.application.*
import io.ktor.server.engine.*
import io.ktor.server.netty.*
import io.ktor.server.plugins.cors.routing.*
import io.ktor.server.plugins.statuspages.*
import io.ktor.server.request.*
import io.ktor.server.response.*
import io.ktor.server.routing.*
import kotlinx.coroutines.*
import kotlinx.serialization.*
import kotlinx.serialization.json.*
import java.io.File

private val mapper = ObjectMapper()
private val schema = JsonSchemaFactory.getInstance(SpecVersion.VersionFlag.V202012)
    .getSchema(File(System.getenv("SCHEMA") ?: "extraction-v1.json").inputStream())

fun parseInput(body: String): Input {
    val tree = json.parseToJsonElement(body).jsonObject
    val extraction = tree["extraction"] ?: throw IllegalArgumentException("extraction required")
    val errors = schema.validate(mapper.readTree(extraction.toString()))
    require(errors.isEmpty()) { errors.first().message }
    return json.decodeFromJsonElement<Input>(tree)
}

private suspend inline fun <reified T> ApplicationCall.send(value: T) =
    respondText(json.encodeToString(value), ContentType.Application.Json)

fun main() {
    val store = Store(System.getenv("JDBC_URL") ?: "jdbc:postgresql://localhost:15455/archon")
    embeddedServer(Netty, host = System.getenv("BIND_HOST") ?: "127.0.0.1", port = System.getenv("PORT")?.toInt() ?: 8080) {
        install(CORS) {
            allowHost("localhost:18081")
            allowHost("127.0.0.1:18081")
            allowHeader(HttpHeaders.ContentType)
        }
        install(StatusPages) {
            exception<IllegalArgumentException> { call, _ -> call.respond(HttpStatusCode.BadRequest, "Invalid request") }
            exception<java.time.format.DateTimeParseException> { call, _ -> call.respond(HttpStatusCode.BadRequest, "Invalid timestamp") }
        }
        routing {
            get("/health") { call.send(mapOf("status" to "ok")) }
            route("/api/v1") {
                post("/ingest") {
                    val input = parseInput(call.receiveText())
                    withContext(Dispatchers.IO) { store.ingest(input) }
                    call.send(mapOf("product" to input.id))
                }
                suspend fun snapshot() = withContext(Dispatchers.IO) { store.read() }
                get("/services") {
                    val data = snapshot()
                    call.send(data.inputs.map(data::service))
                }
                get("/services/{id}") {
                    val data = snapshot()
                    val input = data.inputs.find { it.id == call.parameters["id"] }
                    if (input == null) call.respond(HttpStatusCode.NotFound) else call.send(data.service(input))
                }
                get("/diagrams/c4") { call.send(snapshot().diagram(call.request.queryParameters["level"] ?: "container")) }
                get("/findings") {
                    val query = call.request.queryParameters
                    call.send(snapshot().findings.filter { finding ->
                        listOf("serviceId","status","severity").all { key ->
                            val value = query[key]
                            value == null || value.equals("all", true) ||
                                finding.getValue(key).jsonPrimitive.content.equals(value, true)
                        }
                    })
                }
                get("/impact") {
                    val product = requireNotNull(call.request.queryParameters["product"])
                    val depth = (call.request.queryParameters["depth"] ?: "1").toInt()
                    require(depth in 1..5)
                    val data = snapshot()
                    if (data.inputs.none { it.id == product }) call.respond(HttpStatusCode.NotFound)
                    else call.send(buildJsonObject {
                        put("product", product)
                        put("depth", depth)
                        put("dependents", json.encodeToJsonElement(dependents(product, depth, data.edges)))
                    })
                }
            }
        }
    }.start(wait = true)
}
