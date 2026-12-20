package com.acme.billing.events;

import org.springframework.kafka.core.KafkaTemplate;

public class PaymentEventPublisher {
    public static final String ORDER_PAID_TOPIC = "order.paid";
    private final KafkaTemplate<String, String> kafka;

    public PaymentEventPublisher(KafkaTemplate<String, String> kafka) {
        this.kafka = kafka;
    }

    public void publishOrderPaid(String orderId, String payload) {
        kafka.send(ORDER_PAID_TOPIC, orderId, payload);
    }
}
