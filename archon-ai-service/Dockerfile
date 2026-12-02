# Контекст сборки — корень репозитория: сиду нужны фикстуры контракта из docs/.
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
WORKDIR /app
COPY archon-ai-service/pyproject.toml archon-ai-service/uv.lock archon-ai-service/
RUN cd archon-ai-service && uv sync --frozen --no-dev --no-install-project
COPY archon-ai-service/ archon-ai-service/
COPY docs/architecture/contracts/fixtures/ docs/architecture/contracts/fixtures/
RUN cd archon-ai-service && uv sync --frozen --no-dev
ENV PATH="/app/archon-ai-service/.venv/bin:$PATH"
EXPOSE 8765
CMD ["sh", "-c", "archon-seed archon-ai-service/seed/demo.json && archon-mcp --http --port 8765"]
