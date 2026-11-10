#!/bin/zsh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
FORGE="$ROOT/.contextforge"
export NO_PROXY="127.0.0.1,localhost"
export no_proxy="$NO_PROXY"

if ! curl -sf -m 2 http://127.0.0.1:4444/health >/dev/null; then
  cd "$FORGE"
  nohup ./venv/bin/mcpgateway --host 127.0.0.1 --port 4444 >"$FORGE/gateway.log" 2>&1 &
  for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
    if curl -sf -m 2 http://127.0.0.1:4444/health >/dev/null; then
      break
    fi
    sleep 2
  done
fi

if ! lsof -nP -iTCP:9000 -sTCP:LISTEN >/dev/null 2>&1; then
  cd "$ROOT"
  PYTHONPATH="$ROOT/src" nohup "$FORGE/venv/bin/python" -m mcpgateway.translate \
    --stdio "$ROOT/venv/bin/python -m supplychain.server" \
    --expose-streamable-http \
    --port 9000 \
    --host 127.0.0.1 \
    >"$FORGE/translate.log" 2>&1 &
fi

curl -sf -m 2 http://127.0.0.1:4444/health >/dev/null
lsof -nP -iTCP:9000 -sTCP:LISTEN >/dev/null
echo "Context Forge is up. Bob endpoint: http://127.0.0.1:4444/servers/e8fe0bcea34344d2a3c471c41fdae0f7/mcp"
