"""MCP client used by the Career Agent's Executor to call its tools."""

from __future__ import annotations

import json
from typing import Any

import anyio
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from app.core.config import get_settings
from app.mcp_server.server import INTERNAL_HEADER


class MCPToolError(Exception):
    """The MCP call itself failed (server unreachable, protocol error, tool error flag)."""


def _payload(result: Any) -> dict[str, Any]:
    structured = getattr(result, "structuredContent", None)
    if isinstance(structured, dict):
        if set(structured) == {"result"} and isinstance(structured["result"], dict):
            return structured["result"]
        return structured
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        if text:
            try:
                value = json.loads(text)
                return value if isinstance(value, dict) else {"result": value}
            except ValueError:
                return {"error": "bad_response", "message": text[:300]}
    return {}


async def call_tool(name: str, arguments: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
    """Open an MCP session to the ResumeForge tool server, call one tool, return its JSON reply."""
    s = get_settings()
    timeout = float(timeout or s.AGENT_TOOL_TIMEOUT_SECONDS)
    headers = {INTERNAL_HEADER: s.MCP_INTERNAL_TOKEN}
    try:
        with anyio.fail_after(timeout):
            async with streamablehttp_client(s.AGENT_MCP_URL, headers=headers, timeout=30, sse_read_timeout=timeout) as (
                read, write, _,
            ):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    result = await session.call_tool(name, arguments)
    except TimeoutError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise MCPToolError(f"MCP call to {name} failed: {type(exc).__name__}: {exc}") from exc
    if getattr(result, "isError", False):
        raise MCPToolError(f"MCP tool {name} returned an error: {_payload(result)}")
    return _payload(result)
