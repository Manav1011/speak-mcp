#!/usr/bin/env bash
# Start the speak (TTS MCP) server in the background, unless something already listens on its port.
DIR="$(cd "$(dirname "$0")" && pwd)"
ss -ltn | grep -q ":8765 " && exit 0
cd "$DIR" && exec "$DIR/../.venv/bin/python" "$DIR/server.py" >> "$DIR/server.log" 2>&1
