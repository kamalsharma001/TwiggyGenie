"""Calls the project's own MCP server with the current user's bearer token (official Python client)."""
import asyncio
from typing import Any

import httpx2
from mcp.client import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.agent.exceptions import ToolUnavailable


async def call_tool(url: str, token: str, name: str, arguments: dict[str, Any],
                    timeout: float) -> tuple[bool, dict[str, Any]]:
    """A fresh session per call: nothing stale to reuse, and every call is authenticated again."""
    try:
        http_timeout = httpx2.Timeout(timeout)
        async with asyncio.timeout(timeout):
            async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=http_timeout) as http:
                async with streamable_http_client(url, http_client=http) as streams:
                    async with ClientSession(streams[0], streams[1]) as session:
                        await session.initialize()
                        result = await session.call_tool(name, arguments)
        return bool(result.is_error), dict(result.structured_content or {})
    except Exception as exc:  # noqa: BLE001 - any transport failure is "unavailable"; never leak details
        raise ToolUnavailable(leaf(exc)) from None

def leaf(exc: BaseException) -> str:
    """Class name of the innermost error (anyio wraps failures in ExceptionGroup). Names only, no messages."""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return type(exc).__name__
