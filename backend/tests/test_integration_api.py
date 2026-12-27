"""Phase 6.3: endpoints added for the frontend, and chat cart commands."""
# ruff: noqa: F811  (pytest fixtures imported from the other test modules)
import uuid

from app.agent import cart_commands
from app.providers.provider import DemoProvider
from tests.test_agent import (
    ScriptedProvider,
    add,
    engine,  # noqa: F401
    env,  # noqa: F401
    preview,
    pytestmark,  # noqa: F401
    server,  # noqa: F401
    state_of,
    turn,
    url,  # noqa: F401
)
from tests.test_mcp import new_user, ok, rest


def place(env, token):
    cid = add(env, token)["conversation_id"]
    preview(env, token, cid)
    return turn(env, token, ScriptedProvider(), "yes, place the order", cid)["cards"]["order"]["order_id"]


def test_order_history_is_private_and_filtered(env):
    a, b = new_user(env.base), new_user(env.base)
    first, second = place(env, a), place(env, a)
    rest(env.base, a, "POST", f"/api/orders/{first}/cancel")
    def ids(token, state):
        return [o["order_id"] for o in rest(env.base, token, "GET", f"/api/orders?state={state}").json()["items"]]
    assert ids(a, "all") == [second, first] and ids(a, "active") == [second] and ids(a, "past") == [first]
    assert ids(b, "all") == []
    row = rest(env.base, a, "GET", "/api/orders").json()["items"][0]
    assert row["items"][0]["name"] == "ok" and row["events"][0]["status"] == "PLACED" and row["can_cancel"]
    assert rest(env.base, a, "GET", "/api/orders?limit=1&offset=1").json()["total"] == 2


def test_coordinates_are_paired_and_cleared_with_the_address(env):
    token = new_user(env.base)
    patch = lambda body: rest(env.base, token, "PATCH", "/api/me/profile", json=body)  # noqa: E731
    assert patch({"latitude": 28.6}).status_code == 422
    assert patch({"latitude": 28.6, "longitude": None}).status_code == 422
    assert patch({"latitude": 28.6, "longitude": 77.2}).json()["latitude"] == 28.6
    assert patch({"address_line": "Somewhere else"}).json()["latitude"] is None


def test_cart_command_grammar():
    parse = cart_commands.parse
    assert parse("remove the naan").kind == "remove" and parse("Make it two.").number == 2
    assert parse("reduce naan").kind == "less" and parse("reduce naan to 1").kind == "set"
    for text in ("don't remove the naan", "should I remove it?", "I might remove it later", "add naan"):
        assert parse(text) is None


def test_chat_reduces_and_removes_without_the_model(env):
    token = new_user(env.base)
    cid = add(env, token)["conversation_id"]
    add(env, token, cid=cid)
    preview(env, token, cid)
    model = ScriptedProvider()
    reply = turn(env, token, model, "reduce ok", cid)["reply"]
    assert "1 × ok" in reply and model.requests == [] and state_of(env, cid).pending is None
    assert ok(env.base, token, "view_cart")["items"][0]["quantity"] == 1
    assert "empty" in turn(env, token, model, "remove the ok", cid)["reply"]
    assert "Which dish" in turn(env, token, model, "make it two", cid)["reply"]


def test_retried_chat_removal_applies_once(env):
    token = new_user(env.base)
    cid = add(env, token)["conversation_id"]
    add(env, token, cid=cid)
    add(env, token, cid=cid)
    body = {"message": "reduce ok", "conversation_id": str(cid), "request_id": str(uuid.uuid4())}
    first = rest(env.base, token, "POST", "/api/genie/chat", json=body).json()
    assert rest(env.base, token, "POST", "/api/genie/chat", json=body).json() == first
    assert ok(env.base, token, "view_cart")["items"][0]["quantity"] == 2




def test_demo_provider_cancels_only_on_a_clear_request(env):
    token = new_user(env.base)
    cid = add(env, token)["conversation_id"]
    preview(env, token, cid)
    order = turn(env, token, ScriptedProvider(), "yes, place the order", cid)["cards"]["order"]["order_id"]
    turn(env, token, DemoProvider(), "don't cancel my order", cid)
    assert ok(env.base, token, "track_order", order_id=order)["status"] == "PLACED"
    assert "cancelled" in turn(env, token, DemoProvider(), "cancel my order", cid)["reply"]
    assert ok(env.base, token, "track_order", order_id=order)["status"] == "CANCELLED"
