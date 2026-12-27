import asyncio
from contextlib import asynccontextmanager
from typing import Any

from app.mcp import client as mcp_client


def test_call_tool_forwards_timeout_to_httpx2(monkeypatch: Any) -> None:
    seen: dict[str, Any] = {}

    class FakeHttpClient:
        def __init__(self, *, headers: dict[str, str], timeout: Any) -> None:
            seen["headers"] = headers
            seen["timeout"] = timeout

        async def __aenter__(self) -> "FakeHttpClient":
            return self

        async def __aexit__(self, *_: Any) -> None:
            return None

    @asynccontextmanager
    async def fake_streamable(url: str, http_client: Any = None) -> Any:
        seen["url"] = url
        yield (None, None)

    class FakeResult:
        is_error = False
        structured_content = {"total": 1, "items": []}

    class FakeSession:
        def __init__(self, *_: Any) -> None:
            pass

        async def __aenter__(self) -> "FakeSession":
            return self

        async def __aexit__(self, *_: Any) -> None:
            return None

        async def initialize(self) -> None:
            return None

        async def call_tool(self, name: str, arguments: dict[str, Any]) -> FakeResult:
            seen["tool"] = (name, arguments)
            return FakeResult()

    monkeypatch.setattr(mcp_client.httpx2, "AsyncClient", FakeHttpClient)
    monkeypatch.setattr(mcp_client, "streamable_http_client", fake_streamable)
    monkeypatch.setattr(mcp_client, "ClientSession", FakeSession)

    failed, data = asyncio.run(
        mcp_client.call_tool("http://127.0.0.1:8000/mcp", "tok", "search_restaurants", {"query": "gulab jamun"}, 20.0)
    )
    assert not failed
    assert data == {"total": 1, "items": []}
    assert seen["headers"] == {"Authorization": "Bearer tok"}
    assert seen["timeout"].read == 20.0
    assert seen["timeout"].connect == 20.0
    assert seen["timeout"].write == 20.0
    assert seen["timeout"].pool == 20.0
