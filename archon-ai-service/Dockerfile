FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ARCHON_CORE_URL=http://core:8080 \
    ARCHON_SCHEMA_PATH=/app/extraction-v1.json \
    ARCHON_MCP_HOST=0.0.0.0 \
    ARCHON_MCP_PORT=8765

WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:0.5.14 /uv /usr/local/bin/uv

COPY archon-ai-service/pyproject.toml ./archon-ai-service/pyproject.toml
COPY archon-ai-service/src ./archon-ai-service/src
COPY docs/architecture/contracts/extraction-v1.json ./extraction-v1.json

RUN cd archon-ai-service && uv pip install --system --no-cache .

CMD ["archon-ai", "mcp", "--transport", "http", "--host", "0.0.0.0", "--port", "8765"]
