#!/usr/bin/env bash
# MusePhone Gateway - One-Command Linux Installer for Muse AI Agent
# Usage:
#   bash scripts/install.sh --url "https://.../mcp" --token "YOUR_TOKEN" [--daemon] [--port 8765]

set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_DIR"

PHONE_URL="${MUSE_PHONE_URL:-}"
PHONE_TOKEN="${MUSE_PHONE_TOKEN:-}"
DEVICE_SLUG="${MUSE_PHONE_SLUG:-}"
START_DAEMON=0
PORT=8765
HOST="127.0.0.1"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --url)
      PHONE_URL="$2"
      shift 2
      ;;
    --token)
      PHONE_TOKEN="$2"
      shift 2
      ;;
    --slug)
      DEVICE_SLUG="$2"
      shift 2
      ;;
    --daemon)
      START_DAEMON=1
      shift
      ;;
    --port)
      PORT="$2"
      shift 2
      ;;
    --host)
      HOST="$2"
      shift 2
      ;;
    *)
      echo "[WARN] Unknown option ignored: $1" >&2
      shift
      ;;
  esac
done

echo "==> [1/4] Preparing Python environment in $REPO_DIR ..."
PYTHON_BIN=""
if command -v uv >/dev/null 2>&1; then
  uv venv .venv --allow-existing >/dev/null 2>&1 || uv venv .venv
  uv pip install -e .
  PYTHON_BIN="$REPO_DIR/.venv/bin/python"
  GATEWAY_BIN="$REPO_DIR/.venv/bin/muse-phone-gateway"
elif python3 -m venv .venv >/dev/null 2>&1; then
  "$REPO_DIR/.venv/bin/pip" install --upgrade pip >/dev/null 2>&1 || true
  "$REPO_DIR/.venv/bin/pip" install -e .
  PYTHON_BIN="$REPO_DIR/.venv/bin/python"
  GATEWAY_BIN="$REPO_DIR/.venv/bin/muse-phone-gateway"
else
  echo "[INFO] python3-venv not installed; falling back to user-site pip install..."
  python3 -m pip install --user -e . --break-system-packages 2>/dev/null || python3 -m pip install --user -e .
  PYTHON_BIN="$(command -v python3)"
  GATEWAY_BIN="$PYTHON_BIN -m muse_phone.server"
fi

echo "==> [2/4] Writing local config.yaml (permissions 600) ..."
if [[ ! -f "$REPO_DIR/config.yaml" ]]; then
  cp "$REPO_DIR/config.example.yaml" "$REPO_DIR/config.yaml"
fi
chmod 600 "$REPO_DIR/config.yaml"

MUSE_INSTALL_URL="$PHONE_URL" \
MUSE_INSTALL_TOKEN="$PHONE_TOKEN" \
MUSE_INSTALL_SLUG="$DEVICE_SLUG" \
"$PYTHON_BIN" - <<'PY'
import os
from pathlib import Path
import yaml

cfg_path = Path("config.yaml")
data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
arc = data.setdefault("arc_mcp", {})

if os.environ.get("MUSE_INSTALL_URL"):
    arc["url"] = os.environ["MUSE_INSTALL_URL"].strip()
if os.environ.get("MUSE_INSTALL_TOKEN"):
    arc["bearer_token"] = os.environ["MUSE_INSTALL_TOKEN"].strip()
if os.environ.get("MUSE_INSTALL_SLUG"):
    arc["device_slug"] = os.environ["MUSE_INSTALL_SLUG"].strip()

cfg_path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
PY
chmod 600 "$REPO_DIR/config.yaml"

echo "==> [3/4] Running self-test suite ..."
PYTHONPATH="$REPO_DIR/src" "$PYTHON_BIN" -m unittest discover -s "$REPO_DIR/tests"

if [[ -n "$PHONE_URL" && "$PHONE_URL" != *"127.0.0.1"* ]]; then
  echo "==> [3.5/4] Probing phone endpoint ($PHONE_URL) ..."
  PYTHONPATH="$REPO_DIR/src" "$PYTHON_BIN" - <<'PY' || true
import asyncio
from muse_phone.config import GatewayConfig
from muse_phone.drivers.arc_mcp import ArcMcpDriver

async def probe():
    cfg = GatewayConfig.load("config.yaml")
    drv = ArcMcpDriver(cfg.arc_mcp)
    try:
        state = await drv.get_screen_state(include_screenshot=False, annotate=False)
        print(f"[OK] Connected to phone! Screen={state.width}x{state.height}, Foreground={state.foreground_package or 'unknown'}")
    except Exception as exc:
        print(f"[NOTE] Phone not reachable right now (check screen awake / tunnel / token): {exc}")
    finally:
        await drv.close()

asyncio.run(probe())
PY
fi

if [[ "$START_DAEMON" -eq 1 ]]; then
  echo "==> [4/4] Starting background Streamable-HTTP MCP daemon on http://$HOST:$PORT/mcp ..."
  mkdir -p "$REPO_DIR/logs"
  if [[ -f "$REPO_DIR/.gateway.pid" ]]; then
    OLD_PID="$(cat "$REPO_DIR/.gateway.pid" || true)"
    if [[ -n "$OLD_PID" ]] && kill -0 "$OLD_PID" 2>/dev/null; then
      kill "$OLD_PID" || true
      sleep 1
    fi
  fi
  nohup "$PYTHON_BIN" -m muse_phone.server \
    --config "$REPO_DIR/config.yaml" \
    --transport streamable-http \
    --host "$HOST" \
    --port "$PORT" \
    >"$REPO_DIR/logs/gateway.out.log" 2>&1 &
  NEW_PID=$!
  echo "$NEW_PID" > "$REPO_DIR/.gateway.pid"
  sleep 1
  echo "[OK] Daemon running (PID=$NEW_PID). Health check: http://$HOST:$PORT/health"
else
  echo "==> [4/4] Installation complete!"
fi

cat <<EOF

====================================================================
MusePhone MCP Integration Ready!
====================================================================
Option A (Stdio MCP Config):
{
  "mcpServers": {
    "muse-phone": {
      "command": "$PYTHON_BIN",
      "args": ["-m", "muse_phone.server", "--config", "$REPO_DIR/config.yaml", "--transport", "stdio"]
    }
  }
}

Option B (Streamable HTTP MCP Endpoint):
  Start daemon: bash $REPO_DIR/scripts/install.sh --daemon --port $PORT
  Connect URL : http://$HOST:$PORT/mcp
====================================================================
EOF
