#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
compose() { docker compose -f compose.defense.yaml "$@"; }
compose up -d --wait --wait-timeout 90 "$@"
for i in $(seq 1 90); do
    if curl -fsS http://127.0.0.1:18080/health >/dev/null 2>&1 &&
       curl -fsS http://127.0.0.1:18081/healthz >/dev/null 2>&1; then
        compose exec -T ai archon-ai ingest /demo-repos --all
        echo 'Портал http://127.0.0.1:18081'
        echo 'MCP http://127.0.0.1:8765/mcp'
        exit 0
    fi
    sleep 1
done
compose ps
exit 1
