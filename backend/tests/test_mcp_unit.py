"""MCP failure paths that need no live database."""
import uuid
from types import SimpleNamespace

from starlette.responses import PlainTextResponse
from starlette.testclient import TestClient

from app.auth.security import issue_token
from app.core.config import Settings
from app.mcp import server as mcp_server


def unreachable():
    return Settings(_env_file=None, database_url="postgresql://u:topsecret@127.0.0.1:1/x",
                    jwt_secret="unit-test-signing-key-0123456789abcdef")

def valid_token():
    return issue_token(uuid.uuid4(), unreachable(), 5)  # well-formed, so the database is reached

def test_database_outage_is_503_not_500(monkeypatch):
    monkeypatch.setattr(mcp_server, "get_settings", unreachable)
    app = TestClient(mcp_server.McpAuth(lambda scope, receive, send: PlainTextResponse("reached")(scope, receive, send)))
    response = app.post("/mcp", headers={"Authorization": f"Bearer {valid_token()}"})
    assert response.status_code == 503 and "topsecret" not in response.text

def test_tool_call_reports_outage_without_details(monkeypatch):
    monkeypatch.setattr(mcp_server, "get_settings", unreachable)
    result = mcp_server.run(SimpleNamespace(headers={"authorization": f"Bearer {valid_token()}"}), lambda s, u, now: {})
    assert result.is_error and result.structured_content["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert "topsecret" not in str(result)
