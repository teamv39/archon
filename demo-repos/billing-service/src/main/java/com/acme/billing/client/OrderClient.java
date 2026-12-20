package com.acme.billing.client;

import org.springframework.web.client.RestClient;

public class OrderClient {
    private final RestClient client = RestClient.create("http://order-service:8081");

    public String getOrder(String orderId) {
        // Call order-service: GET /api/v1/orders/{id}
        return client.get()
            .uri("/api/v1/orders/{id}", orderId)
            .retrieve()
            .body(String.class);
    }
}
