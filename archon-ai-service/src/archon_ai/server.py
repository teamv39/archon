"""MCP-сервер Archon (ARCH-70): инструмент find_dependents на графе тенанта.

Запуск:
    archon-mcp                      # stdio, для Cursor / Claude Code
    archon-mcp --http --port 8765   # streamable HTTP, для docker compose

Тенант — переменная ARCHON_TENANT (по умолчанию demo). Авторизация MCP по токену
тенанта (ADR-0010, п. 6) — следующим шагом.
"""

import argparse
import json
import os

from fastmcp import FastMCP

from archon_ai.graph import AgeGraph, load_snapshot
from archon_ai.impact import find_dependents as analyze

mcp = FastMCP("Archon")


@mcp.tool()
def find_dependents(product: str, depth: int = 2) -> str:
    """Кого заденет изменение продукта: потребители в других репозиториях с доказательствами.

    Используй перед изменением API, схемы событий или данных сервиса. Для каждого
    потребителя возвращается путь связей и evidence_files — файлы и строки в коде,
    где видна зависимость. needs_review=true значит, что связь извлечена неуверенно.

    Args:
        product: slug продукта, например "billing-service".
        depth: глубина цепочки зависимостей, 1–5 (по умолчанию 2).
    """
    graph = AgeGraph.connect(os.getenv("ARCHON_TENANT", "demo"))
    try:
        result = analyze(load_snapshot(graph), product, depth)
    finally:
        graph.conn.close()
    return json.dumps(result, ensure_ascii=False, indent=2)


def main() -> None:
    parser = argparse.ArgumentParser(description="Archon MCP server")
    parser.add_argument("--http", action="store_true", help="streamable HTTP вместо stdio")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if args.http:
        mcp.run(transport="http", host=args.host, port=args.port)
    else:
        mcp.run()


if __name__ == "__main__":
    main()
