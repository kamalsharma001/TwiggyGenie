"""Phase 6.1: retries, lost responses, interruption, restarts and claims.
Scripted model (NOT a real LLM), real MCP server process, real PostgreSQL."""
import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agent import orchestrator, policy
from app.agent.exceptions import LLMTimeout, ToolUnavailable
from app.agent.requests import run_chat
from app.auth.security import authenticate
from app.core.config import ROOT
from app.models import CartItem, IdempotencyKey, Order
from app.services.commerce import CommerceError
from tests.agent_helpers import ScriptedProvider, call, say
from tests.test_agent import add, env, preview, state_of, turn  # noqa: F401
from tests.test_commerce import did, engine, orders  # noqa: F401
from tests.test_database import pytestmark, url  # noqa: F401
from tests.test_mcp import SECRET, new_user, ok, server  # noqa: F401


class Crash(BaseException):
    """Stands in for process death: nothing in the application catches it."""


def send(env, token, provider, message, rid, cid=None, action=None):  # noqa: F811
    with Session(env.engine) as session:
        user, _, _ = authenticate(session, token, env.settings)
        return run_chat(session, user, token, env.settings, provider, message, cid, action, rid)


def add_action(name="ok"):
    return {"type": "add_to_cart", "dish_id": str(did(name)), "quantity": 1}


def quantity(env, token):  # noqa: F811
    cart = ok(env.base, token, "view_cart")
    return sum(i["quantity"] for i in cart["items"])


def break_tool(monkeypatch, name, *, after=True, error=None):
    """Lose the response of one tool call, after (or before) the server has executed it."""
    real = orchestrator.call_tool

    async def broken(url_, token, tool, args, timeout):
        if tool != name:
            return await real(url_, token, tool, args, timeout)
        if after:
            await real(url_, token, tool, args, timeout)
        raise error or ToolUnavailable("ReadTimeout")

    monkeypatch.setattr(orchestrator, "call_tool", broken)
    return lambda: monkeypatch.setattr(orchestrator, "call_tool", real)


def ready(env, token, dish="ok"):  # noqa: F811
    cid = add(env, token, dish)["conversation_id"]
    preview(env, token, cid)
    return cid


# ---------- same request ID ----------
def test_same_id_returns_saved_result_once(env):  # noqa: F811
    token, rid = new_user(env.base), uuid.uuid4()
    first = send(env, token, ScriptedProvider(), "Add", rid, action=add_action())
    provider = ScriptedProvider()
    again = send(env, token, provider, "Add", rid, action=add_action())
    assert again == first and provider.requests == [] and quantity(env, token) == 1
    with pytest.raises(CommerceError, match="REQUEST_ID_REUSED"):
        send(env, token, ScriptedProvider(), "Add two", rid, action=add_action())
    with pytest.raises(CommerceError, match="REQUEST_ID_REUSED"):
        send(env, token, ScriptedProvider(), "Add", rid, action=add_action("big"))
    assert quantity(env, token) == 1


def test_ids_are_scoped_to_the_user(env):  # noqa: F811
    rid, a, b = uuid.uuid4(), new_user(env.base), new_user(env.base)
    first = send(env, a, ScriptedProvider(), "Add", rid, action=add_action())
    other = send(env, b, ScriptedProvider(), "Add", rid, action=add_action())
    assert first["conversation_id"] != other["conversation_id"] and quantity(env, b) == 1


def test_concurrent_duplicates_execute_once(env):  # noqa: F811
    token, rid = new_user(env.base), uuid.uuid4()
    entered, release = threading.Event(), threading.Event()

    class Slow(ScriptedProvider):
        async def complete(self, messages, tools):
            entered.set()
            await asyncio.to_thread(release.wait, 10)
            return await super().complete(messages, tools)

    with ThreadPoolExecutor(1) as pool:
        running = pool.submit(send, env, token, Slow(say("Hello.")), "hi", rid)
        assert entered.wait(10)
        for _ in range(3):
            with pytest.raises(CommerceError, match="REQUEST_IN_PROGRESS"):
                send(env, token, ScriptedProvider(), "hi", rid)
        release.set()
        done = running.result(20)
    assert send(env, token, ScriptedProvider(), "hi", rid) == done


def test_simultaneous_identical_adds(env):  # noqa: F811
    token, rid = new_user(env.base), uuid.uuid4()

    def one(_):
        try:
            return send(env, token, ScriptedProvider(), "Add", rid, action=add_action())["turn_id"]
        except CommerceError as exc:
            return exc.code

    with ThreadPoolExecutor(6) as pool:
        results = set(pool.map(one, range(6)))
    assert len(results - {"REQUEST_IN_PROGRESS"}) == 1 and quantity(env, token) == 1


def test_unknown_conversation_leaves_no_record(env):  # noqa: F811
    token, rid = new_user(env.base), uuid.uuid4()
    with pytest.raises(CommerceError, match="CONVERSATION_NOT_FOUND"):
        send(env, token, ScriptedProvider(), "hi", rid, cid=uuid.uuid4())
    with Session(env.engine) as s:
        assert s.scalar(select(func.count()).select_from(IdempotencyKey)
                        .where(IdempotencyKey.request_id == rid)) == 0


# ---------- lost responses ----------
def test_lost_cart_response_is_not_reported_as_unchanged(env, monkeypatch):  # noqa: F811
    token, rid = new_user(env.base), uuid.uuid4()
    restore = break_tool(monkeypatch, "add_to_cart")
    lost = send(env, token, ScriptedProvider(), "Add", rid, action=add_action())
    assert "couldn't confirm" in lost["reply"] and "Nothing was changed" not in lost["reply"]
    assert lost["cards"]["cart"]["items"][0]["quantity"] == 1
    restore()
    assert send(env, token, ScriptedProvider(), "Add", rid, action=add_action()) == lost
    assert quantity(env, token) == 1


def test_model_timeout_after_add_reports_the_change(env):  # noqa: F811
    token = new_user(env.base)
    provider = ScriptedProvider(call("add_to_cart", dish_id=str(did("ok"))), LLMTimeout("t"))
    result = turn(env, token, provider, "add one")
    assert result["error"] == "LLM_TIMEOUT" and "cart was updated" in result["reply"]
    assert "Nothing was changed" not in result["reply"] and quantity(env, token) == 1


def test_timeout_with_no_change_says_so(env):  # noqa: F811
    token = new_user(env.base)
    assert "Nothing was changed" in turn(env, token, ScriptedProvider(LLMTimeout("t")), "hi")["reply"]


def test_lost_placement_response_finds_the_order(env, monkeypatch):  # noqa: F811
    token = new_user(env.base)
    cid, start = ready(env, token), orders(env.engine)
    restore = break_tool(monkeypatch, "place_order")
    lost = turn(env, token, ScriptedProvider(), "yes place the order", cid)
    assert orders(env.engine) == start + 1 and lost["phase"] == "PLACED"
    assert "Your order is placed" in lost["reply"] and "Nothing was" not in lost["reply"]
    assert state_of(env, cid).known_orders == [lost["cards"]["order"]["order_id"]]
    restore()
    again = turn(env, token, ScriptedProvider(), "yes place the order", cid)
    assert "Nothing new was placed" in again["reply"] and orders(env.engine) == start + 1


def test_placement_that_never_arrived_is_unconfirmed_then_safe(env, monkeypatch):  # noqa: F811
    token = new_user(env.base)
    cid, start = ready(env, token), orders(env.engine)
    restore = break_tool(monkeypatch, "place_order", after=False)
    lost = turn(env, token, ScriptedProvider(), "yes place the order", cid)
    assert "couldn't confirm whether your order was placed" in lost["reply"]
    assert lost["phase"] == "AWAITING_CONFIRMATION" and orders(env.engine) == start
    restore()
    assert turn(env, token, ScriptedProvider(), "yes place the order", cid)["phase"] == "PLACED"
    assert orders(env.engine) == start + 1


def test_high_value_approval_survives_lost_responses(env, monkeypatch):  # noqa: F811
    token = new_user(env.base, budget=10000)
    cid, start = ready(env, token, "big"), orders(env.engine)
    restore = break_tool(monkeypatch, "place_order")
    lost = turn(env, token, ScriptedProvider(), "yes place the order", cid)
    assert orders(env.engine) == start and "couldn't confirm" in lost["reply"]
    restore()
    second = turn(env, token, ScriptedProvider(), "yes place the order", cid)
    assert second["phase"] == "AWAITING_SECOND_CONFIRMATION" and orders(env.engine) == start
    break_tool(monkeypatch, "place_order")
    placed = turn(env, token, ScriptedProvider(), "yes I approve", cid)
    assert placed["phase"] == "PLACED" and orders(env.engine) == start + 1


def test_lost_cancel_response_is_verified(env, monkeypatch):  # noqa: F811
    token = new_user(env.base)
    cid = ready(env, token)
    order_id = turn(env, token, ScriptedProvider(), "yes place the order", cid)["cards"]["order"]["order_id"]
    break_tool(monkeypatch, "cancel_order", after=False)
    model = ScriptedProvider(call("cancel_order", order_id=order_id))
    kept = turn(env, token, model, "cancel my order", cid)
    assert "couldn't confirm the cancellation" in kept["reply"] and "recorded as placed" in kept["reply"]
    monkeypatch.undo()
    break_tool(monkeypatch, "cancel_order")
    gone = turn(env, token, ScriptedProvider(call("cancel_order", order_id=order_id)), "cancel my order", cid)
    assert "recorded as cancelled" in gone["reply"]


# ---------- interruption and recovery ----------
def test_interrupted_placement_is_reconciled_not_replayed(env, monkeypatch):  # noqa: F811
    token, rid = new_user(env.base), uuid.uuid4()
    cid, start = ready(env, token), orders(env.engine)
    restore = break_tool(monkeypatch, "place_order", error=Crash())
    with pytest.raises(Crash):
        send(env, token, ScriptedProvider(), "yes place the order", rid, cid)
    restore()
    assert state_of(env, cid).pending is not None and orders(env.engine) == start + 1
    tools = []
    monkeypatch.setattr(orchestrator, "tool", lambda *a: tools.append(a))
    result = send(env, token, ScriptedProvider(), "yes place the order", rid, cid)
    assert result["error"] == "INTERRUPTED" and "Your order is placed" in result["reply"]
    assert tools == [] and orders(env.engine) == start + 1
    assert send(env, token, ScriptedProvider(), "yes place the order", rid, cid) == result


def test_interrupted_add_is_not_run_again(env, monkeypatch):  # noqa: F811
    token, rid = new_user(env.base), uuid.uuid4()
    restore = break_tool(monkeypatch, "add_to_cart", error=Crash())
    with pytest.raises(Crash):
        send(env, token, ScriptedProvider(), "Add", rid, action=add_action())
    restore()
    result = send(env, token, ScriptedProvider(), "Add", rid, action=add_action())
    assert result["error"] == "INTERRUPTED" and "1 ×" in result["reply"] and quantity(env, token) == 1


def test_new_message_after_crash_does_not_order_twice(env, monkeypatch):  # noqa: F811
    token = new_user(env.base)
    cid, start = ready(env, token), orders(env.engine)
    restore = break_tool(monkeypatch, "place_order", error=Crash())
    with pytest.raises(Crash):
        send(env, token, ScriptedProvider(), "yes place the order", uuid.uuid4(), cid)
    restore()
    result = send(env, token, ScriptedProvider(), "yes place the order", uuid.uuid4(), cid)
    assert "already placed" in result["reply"] and orders(env.engine) == start + 1


class HangingModel(BaseHTTPRequestHandler):
    """OpenAI-compatible endpoint: asks for one add_to_cart, then never answers."""
    hung = threading.Event()
    release = threading.Event()
    calls = 0

    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers["content-length"]))
        type(self).calls += 1
        if type(self).calls > 1:
            self.hung.set()
            self.release.wait(30)
            return
        tool = {"id": "c1", "type": "function", "function": {
            "name": "add_to_cart", "arguments": json.dumps({"dish_id": str(did("ok"))})}}
        body = json.dumps({"choices": [{"message": {"content": None, "tool_calls": [tool]}}]}).encode()
        self.send_response(200)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def start_api(env, port, model_url):  # noqa: F811
    cfg = os.environ | {"DATABASE_URL": env.url, "JWT_SECRET": SECRET,
                        "MCP_URL": f"http://127.0.0.1:{port}/mcp",
                        "LLM_PROVIDER": "openai_compatible", "LLM_MODEL": "fake", "LLM_API_KEY": "not-a-key",
                        "LLM_BASE_URL": model_url, "LLM_TIMEOUT": "60"}
    process = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port),
                                "--log-level", "warning"], env=cfg, cwd=ROOT / "backend")
    for _ in range(100):
        try:
            if httpx.get(f"http://127.0.0.1:{port}/health/live").status_code == 200:
                return process
        except httpx.HTTPError:
            time.sleep(0.1)
    process.kill()
    raise RuntimeError("API did not start")


def test_killed_server_recovers_without_repeating(env):  # noqa: F811
    """SIGKILL mid-turn, after the cart write committed; restart; retry the same request_id."""
    model = ThreadingHTTPServer(("127.0.0.1", 0), HangingModel)
    threading.Thread(target=model.serve_forever, daemon=True).start()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    model_url = f"http://127.0.0.1:{model.server_port}"
    token = new_user(env.base)
    body = {"message": "add one", "request_id": str(uuid.uuid4())}
    headers, chat = {"Authorization": f"Bearer {token}"}, f"http://127.0.0.1:{port}/api/genie/chat"
    api = start_api(env, port, model_url)
    try:
        with ThreadPoolExecutor(1) as pool:
            doomed = pool.submit(httpx.post, chat, json=body, headers=headers, timeout=60)
            assert HangingModel.hung.wait(20)
            busy = httpx.post(chat, json=body, headers=headers, timeout=20)
            assert busy.status_code == 409 and busy.json()["error"]["code"] == "REQUEST_IN_PROGRESS"
            api.kill()
            api.wait()
            with pytest.raises(httpx.HTTPError):
                doomed.result(20)
        api = start_api(env, port, model_url)
        first = httpx.post(chat, json=body, headers=headers, timeout=30)
        assert first.status_code == 200 and first.json()["error"] == "INTERRUPTED", first.text
        assert httpx.post(chat, json=body, headers=headers, timeout=30).json() == first.json()
        assert HangingModel.calls == 2 and quantity(env, token) == 1
    finally:
        HangingModel.release.set()
        api.kill()
        api.wait()
        model.shutdown()


# ---------- REST ----------
def test_rest_cart_add_is_idempotent(env):  # noqa: F811
    token, rid = new_user(env.base), str(uuid.uuid4())
    headers = {"Authorization": f"Bearer {token}"}

    def post(**extra):
        return httpx.post(f"{env.base}/api/cart/items", headers=headers, timeout=30,
                          json={"dish_id": str(did("ok")), "quantity": 1, "request_id": rid} | extra)

    with ThreadPoolExecutor(8) as pool:
        responses = list(pool.map(lambda _: post(), range(8)))
    assert {r.status_code for r in responses} == {200}
    assert len({json.dumps(r.json(), sort_keys=True) for r in responses}) == 1
    with Session(env.engine) as s:
        line = responses[0].json()["items"][0]["item_id"]
        assert s.get(CartItem, uuid.UUID(line)).quantity == 1
    changed = post(quantity=2)
    assert changed.status_code == 409 and changed.json()["error"]["code"] == "REQUEST_ID_REUSED"
    assert post(request_id=str(uuid.uuid4())).json()["items"][0]["quantity"] == 2


def test_rest_repeat_after_cancel_reports_current_status(env):  # noqa: F811
    token = new_user(env.base)
    headers = {"Authorization": f"Bearer {token}"}
    ready(env, token)
    confirmation = ok(env.base, token, "preview_order")["confirmation_id"]
    body = {"confirmation_id": confirmation}
    first = httpx.post(f"{env.base}/api/orders", json=body, headers=headers).json()
    httpx.post(f"{env.base}/api/orders/{first['order_id']}/cancel", headers=headers).raise_for_status()
    again = httpx.post(f"{env.base}/api/orders", json=body, headers=headers).json()
    assert again["order_id"] == first["order_id"] and again["order_status"] == "CANCELLED"
    with Session(env.engine) as s:
        assert s.get(Order, uuid.UUID(first["order_id"])).status == "CANCELLED"


# ---------- claims ----------
FALSE_CLAIMS = ["Your order has been placed.", "I've placed it!", "I cancelled it for you.",
                "Your order has been cancelled.", "It's been delivered.", "Your food is out for delivery.",
                "Your order is confirmed.", "It will be on its way soon.", "Aapka order cancel ho gaya.",
                "Refunded already."]


@pytest.mark.parametrize("text", FALSE_CLAIMS)
def test_claim_is_replaced(text):
    assert policy.check_reply(text) != text


def test_model_cannot_report_outcomes(env):  # noqa: F811
    token = new_user(env.base)
    for claim in FALSE_CLAIMS[:4]:
        assert turn(env, token, ScriptedProvider(say(claim)), "thanks")["reply"] != claim


def test_status_questions_use_the_backend(env):  # noqa: F811
    token = new_user(env.base)
    cid = ready(env, token)
    turn(env, token, ScriptedProvider(), "yes place the order", cid)
    lie = ScriptedProvider(say("Delivered! Enjoy."))
    asked = turn(env, token, lie, "where is my order?", cid)
    assert "recorded as placed" in asked["reply"] and "Delivered" not in asked["reply"]
    kept = turn(env, token, ScriptedProvider(say("Done, cancelled.")), "cancel my order", cid)
    assert kept["reply"].startswith("I haven't cancelled anything.") and "recorded as placed" in kept["reply"]
    order_id = state_of(env, cid).known_orders[-1]
    tracked = ScriptedProvider(call("track_order", order_id=order_id), say("It was delivered an hour ago."))
    assert "delivered" not in turn(env, token, tracked, "track it", cid)["reply"]
    cancelled = ScriptedProvider(call("cancel_order", order_id=order_id), say("All sorted."))
    assert "recorded as cancelled" in turn(env, token, cancelled, "cancel my order", cid)["reply"]


def test_status_question_with_no_order(env):  # noqa: F811
    token = new_user(env.base)
    reply = turn(env, token, ScriptedProvider(say("Arriving now!")), "where is my food")["reply"]
    assert "can't report a status" in reply


def test_recovered_order_is_always_mentioned(env, monkeypatch):  # noqa: F811
    token = new_user(env.base)
    cid = ready(env, token)
    restore = break_tool(monkeypatch, "place_order", error=Crash())
    with pytest.raises(Crash):
        turn(env, token, ScriptedProvider(), "yes place the order", cid)
    restore()
    result = turn(env, token, ScriptedProvider(say("Hello.")), "hi", cid)
    assert result["reply"].startswith("Your order is placed") and result["reply"].endswith("Hello.")


def test_cancel_wording_while_preview_waits(env):  # noqa: F811
    token = new_user(env.base)
    cid, start = ready(env, token), orders(env.engine)
    result = turn(env, token, ScriptedProvider(say("Cancelled.")), "cancel the order", cid)
    assert result["reply"].startswith("I haven't cancelled or placed anything")
    assert result["phase"] == "AWAITING_CONFIRMATION" and orders(env.engine) == start
