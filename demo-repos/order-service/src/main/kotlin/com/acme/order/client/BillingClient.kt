package com.acme.order.client

import org.springframework.web.client.RestClient

class BillingClient(baseUrl: String = "http://billing-service:8082") {
    private val client = RestClient.builder().baseUrl(baseUrl).build()

    fun createInvoice(payload: Map<String, Any>): String? {
        // Call billing-service: POST /api/v1/invoices
        return client.post()
            .uri("/api/v1/invoices")
            .body(payload)
            .retrieve()
            .body(String::class.java)
    }
}
