#!/bin/sh
# Start script for Render: create/upgrade the database tables, then run the API on Render's port.
# The Career Agent calls the MCP tools on this same server, so AGENT_MCP_URL points at its own port.
set -e
PORT="${PORT:-10000}"
export AGENT_MCP_URL="http://127.0.0.1:${PORT}/mcp/"
alembic upgrade head
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT}" --proxy-headers --forwarded-allow-ips="*"
