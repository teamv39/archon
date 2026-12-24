"""Kafka consumer for order.paid events."""

import httpx

ORDER_SERVICE_URL = "http://order-service:8081"
CONSUME_TOPIC = "order.paid"  # from billing-service


async def handle_order_paid(order_id: str) -> dict:
    # Call order-service: GET /api/v1/orders/{id}
    async with httpx.AsyncClient(base_url=ORDER_SERVICE_URL) as client:
        response = await client.get(f"/api/v1/orders/{order_id}")
        response.raise_for_status()
        return response.json()
