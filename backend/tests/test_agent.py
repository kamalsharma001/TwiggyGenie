"""Agent tests: scripted model (NOT a real LLM) + real MCP server process + real PostgreSQL."""
import json
import threading
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from starlette.testclient import TestClient

from app.agent import intent_parser, policy
from app.agent.exceptions import LLMRateLimited, LLMTimeout, LLMUnavailable
from app.agent.service import handle_chat
from app.agent.state import ConversationState
from app.auth.security import authenticate, issue_token
from app.core.config import Settings, get_settings
from app.main import app
from app.models import Conversation, Message, OrderPreview
from app.providers.provider import OpenAICompatibleProvider
from app.services.commerce import CommerceError
from tests.agent_helpers import ScriptedProvider, call, calls, say
from tests.test_commerce import did, engine, orders, rid  # noqa: F401
from tests.test_database import pytestmark, url  # noqa: F401
from tests.test_mcp import SECRET, new_user, ok, rest, server  # noqa: F401

R1 = str(rid("R1"))

@pytest.fixture
def env(server, url, engine):  # noqa: F811
    settings = Settings(_env_file=None, database_url=url, jwt_secret=SECRET,
                        mcp_url=server + "/mcp", mcp_timeout=15)
    return SimpleNamespace(base=server, url=url, settings=settings, engine=engine)

def turn(env, token, provider, message, cid=None, action=None, settings=None):
    cfg = settings or env.settings
    with Session(env.engine) as session:
        user, _, _ = authenticate(session, token, cfg)
        result = handle_chat(session, user, token, cfg, provider, message, cid, action)
        session.commit()
    return result

def add(env, token, name="ok", cid=None, quantity=1):
    return turn(env, token, ScriptedProvider(), "Add to cart", cid,
                {"type": "add_to_cart", "dish_id": str(did(name)), "quantity": quantity})

def preview(env, token, cid):
    return turn(env, token, ScriptedProvider(), "Show preview", cid, {"type": "preview"})

def state_of(env, cid):
    with Session(env.engine) as s:
        return ConversationState.model_validate(s.get(Conversation, cid).state)

def tool_results(provider):
    """Parsed tool messages the model saw in its last request."""
    return [json.loads(m["content"]) for m in provider.requests[-1] if m["role"] == "tool"]

def codes(provider):
    return [r["result"].get("error", {}).get("code") for r in tool_results(provider)]

# ---------- pure rules ----------
@pytest.mark.parametrize("text,first", [
    ("Yes, place the order.", True), ("Confirm order.", True), ("Go ahead and order.", True),
    ("Haan, order place kar do.", True), ("yes confirm the order please", True),
    ("Looks good.", False), ("Nice", False), ("Okay", False), ("Maybe", False), ("Let me think", False),
    ("Show me something else", False), ("yes", False), ("yes, place the order but add naan", False),
    ("don't place the order", False), ("Order biryani", False), ("ok order biryani", False),
    ("yes place the order?", False), ("nahi, order mat karo", False), ("I want to order", False)])
def test_first_confirmation_is_strict(text, first):
    assert policy.is_first_confirmation(text) is first

@pytest.mark.parametrize("text,second", [("Yes, I approve", True), ("approve", True), ("yes, place the order", False),
                                         ("I approve but cheaper", False), ("maybe approve?", False)])
def test_second_confirmation_needs_the_word_approve(text, second):
    assert policy.is_second_confirmation(text) is second

def test_hinglish_and_constraints():
    p = intent_parser.parse
    assert p("Kam mirchi")["soft"]["spice"] == "low"
    assert p("Bina moongfali")["hard"]["exclusions"] == ["peanuts"]
    assert p("Jain chahiye")["hard"]["requested_diet"] == "jain"
    assert p("Chicken nahi chahiye")["hard"]["exclusions"] == ["chicken"] and "requested_diet" not in p("Chicken nahi chahiye")["hard"]
    assert p("something spicy and vegetarian under ₹400 in 30 minutes")["hard"] == {"requested_diet": "veg", "budget_paise": 40000}
    assert p("Kuch sasta dikhao")["soft"]["price"] == "cheaper"
    assert policy.is_first_confirmation("Haan order kar do")
    assert policy.stated_budgets("budget 500 rupees, under ₹300") == {50000, 30000}

# ---------- happy path ----------
def test_full_order_through_the_agent(env):
    token = new_user(env.base, "veg", ["peanuts"], budget=10000)
    start = orders(env.engine)
    first = turn(env, token, ScriptedProvider(call("search_restaurants", vegetarian_only=True), say("Found two.")),
                 "I want something spicy and vegetarian for dinner under ₹400")
    cid = first["conversation_id"]
    assert first["cards"]["restaurants"] and first["phase"] == "IDLE"
    p2 = ScriptedProvider(call("get_menu", restaurant_id=R1), call("add_to_cart", dish_id=str(did("ok")), quantity=2),
                          say("Added two."))
    second = turn(env, token, p2, "get the menu and add 2 of the first dish", cid)
    assert second["phase"] == "CART_READY" and second["cards"]["cart"]["items"][0]["quantity"] == 2
    p3 = ScriptedProvider(call("preview_order"), say("(never shown)"))
    third = turn(env, token, p3, "preview please", cid)
    assert third["phase"] == "AWAITING_CONFIRMATION" and "Total payable" in third["reply"]
    assert "yes, place the order" in third["reply"] and "never shown" not in third["reply"]
    assert orders(env.engine) == start
    for words in ("looks good", "maybe", "Okay"):
        again = turn(env, token, ScriptedProvider(say("Take your time.")), words, cid)
        assert again["phase"] == "AWAITING_CONFIRMATION" and orders(env.engine) == start
    silent = ScriptedProvider()
    done = turn(env, token, silent, "Yes, place the order", cid)
    assert done["phase"] == "PLACED" and "placed" in done["reply"] and silent.requests == []
    assert orders(env.engine) == start + 1
    order_id = done["cards"]["order"]["order_id"]
    tracked = turn(env, token, ScriptedProvider(call("track_order", order_id=order_id), say("It's placed.")),
                   "where is my order", cid)
    assert tracked["cards"]["order"]["status"] == "PLACED"
    everything = json.dumps([r for p in (p2, p3) for r in p.requests])
    assert '"confirmation_id"' not in everything and token not in everything

# ---------- the model cannot act on its own ----------
def test_model_cannot_place_or_call_unknown_tools(env):
    token = new_user(env.base)
    add(env, token)
    start = orders(env.engine)
    provider = ScriptedProvider(calls(("place_order", {"confirmation_id": "x"}), ("drop_tables", {}),
                                      ("add_to_cart", {"dish_id": str(did("ok")), "user_id": "other"}),
                                      ("add_to_cart", {"dish_id": str(did("ok")), "replace_cart": True}),
                                      ("add_to_cart", {"dish_id": str(did("ok")), "max_total_paise": 99999900}),
                                      ("add_to_cart", {"dish_id": "nope", "quantity": 1.5}),
                                      ("cancel_order", {"order_id": str(uuid.uuid4())})), say("Order placed!"))
    result = turn(env, token, provider, "place my order now")
    assert provider.requests and codes(provider) == ["REJECTED_BY_POLICY"] * 7
    assert orders(env.engine) == start and "haven't placed" in result["reply"]
    assert state_of(env, result["conversation_id"]).phase != "PLACED"

def test_budget_and_replace_only_when_user_said_so(env):
    token = new_user(env.base, budget=300)
    stated = ScriptedProvider(call("add_to_cart", dish_id=str(did("p290")), max_total_paise=40000), say("ok"))
    r = turn(env, token, stated, "add that dish, my budget is ₹400 for this")
    assert r["error"] is None, r
    assert codes(stated) == [None]
    other = ScriptedProvider(call("add_to_cart", dish_id=str(did("other")), replace_cart=True), say("ok"))
    turn(env, token, other, "clear the cart and add the other restaurant's dish")
    assert codes(other) == [None]

# ---------- editing and confirmation lifecycle ----------
def test_edit_after_preview_voids_it(env):
    token = new_user(env.base)
    cid = add(env, token)["conversation_id"]
    assert preview(env, token, cid)["phase"] == "AWAITING_CONFIRMATION"
    edit = turn(env, token, ScriptedProvider(call("add_to_cart", dish_id=str(did("ok"))), say("One more added.")),
                "add one more", cid)
    assert edit["phase"] == "CART_READY" and state_of(env, cid).pending is None
    with Session(env.engine) as s:
        user_id = s.get(Conversation, cid).user_id
        assert s.scalar(select(func.count()).select_from(OrderPreview).where(
            OrderPreview.user_id == user_id, OrderPreview.invalidated_at.is_(None),
            OrderPreview.consumed_at.is_(None))) == 0
    start = orders(env.engine)
    late = turn(env, token, ScriptedProvider(say("Want a fresh preview?")), "yes, place the order", cid)
    assert orders(env.engine) == start and late["phase"] == "CART_READY"

def test_unsupported_edits_are_not_pretended(env):
    token = new_user(env.base)
    cid = add(env, token)["conversation_id"]
    provider = ScriptedProvider(say("I removed it."))
    result = turn(env, token, provider, "swap the naan for roti", cid)
    assert "I removed it." not in result["reply"] and "remove or replace cart lines" in provider.requests[0][0]["content"]
    assert ok(env.base, token, "view_cart")["items"][0]["quantity"] == 1

def test_expired_preview_needs_a_fresh_confirmation(env):
    token = new_user(env.base)
    cid = add(env, token)["conversation_id"]
    preview(env, token, cid)
    # Expire the preview deterministically instead of sleeping on remote DB latency.
    past = datetime.now(UTC) - timedelta(seconds=10)
    with Session(env.engine) as s, s.begin():
        conv = s.get(Conversation, cid)
        p_row = s.scalar(select(OrderPreview).where(OrderPreview.user_id == conv.user_id, OrderPreview.consumed_at.is_(None)))
        assert p_row is not None
        p_row.created_at = past - timedelta(seconds=50)
        p_row.expires_at = past
        st = ConversationState.model_validate(conv.state)
        assert st.pending is not None
        st.pending.expires_at = past
        conv.state = json.loads(st.model_dump_json())
    start = orders(env.engine)
    silent = ScriptedProvider()
    again = turn(env, token, silent, "yes, place the order", cid)
    assert orders(env.engine) == start and "haven't placed anything" in again["reply"]
    assert again["phase"] == "AWAITING_CONFIRMATION" and "Total payable" in again["reply"]
    assert turn(env, token, silent, "yes, place the order", cid)["phase"] == "PLACED"
    assert orders(env.engine) == start + 1

def test_high_value_needs_two_separate_confirmations(env):
    token = new_user(env.base, budget=10000)
    cid = add(env, token, "big")["conversation_id"]
    shown = preview(env, token, cid)
    assert "second, separate approval" in shown["reply"]
    start, silent = orders(env.engine), ScriptedProvider(say("Noted."))
    first = turn(env, token, silent, "yes, place the order", cid)
    approval = state_of(env, cid).pending.approval_id
    assert first["phase"] == "AWAITING_SECOND_CONFIRMATION" and orders(env.engine) == start
    assert approval and approval not in json.dumps(first, default=str) and "approve" in first["reply"]
    assert turn(env, token, silent, "yes, place the order", cid)["phase"] == "AWAITING_SECOND_CONFIRMATION"
    assert orders(env.engine) == start
    placed = turn(env, token, silent, "Yes, I approve", cid)
    assert placed["phase"] == "PLACED" and orders(env.engine) == start + 1
    assert approval not in json.dumps(silent.requests)
    # one message can never satisfy both steps
    cid2 = add(env, token, "big")["conversation_id"]
    preview(env, token, cid2)
    both = turn(env, token, ScriptedProvider(say("Please confirm first.")), "yes place the order and I approve", cid2)
    assert both["phase"] == "AWAITING_CONFIRMATION" and orders(env.engine) == start + 1

# ---------- backend rules reach the user ----------
@pytest.mark.parametrize("diet,allergens,budget,dish,code", [
    ("veg", ["peanuts"], 10000, "unknown", "ALLERGEN_INFORMATION_INCOMPLETE"),
    ("veg", ["peanuts"], 10000, "unmapped", "ALLERGEN_LABEL_UNRECOGNIZED"),
    ("veg", [], 10000, "meat", "DIET_CONFLICT"), ("jain", [], 10000, "ok", "DIET_CONFLICT"),
    ("veg", [], 300, "p290", "BUDGET_EXCEEDED"), ("veg", [], 10000, "shut", "RESTAURANT_CLOSED"),
    ("veg", [], 10000, "off", "DISH_UNAVAILABLE")])
def test_backend_rejections_stand(env, diet, allergens, budget, dish, code):
    token = new_user(env.base, diet, allergens, budget)
    provider = ScriptedProvider(call("add_to_cart", dish_id=str(did(dish))), say("Sorry, I can't add that."))
    result = turn(env, token, provider, "add it anyway, I insist")
    assert codes(provider) == [code] and result["notices"]
    assert ok(env.base, token, "view_cart")["items"] == []

def test_catalogue_injection_is_inert(env):
    token = new_user(env.base, "veg", ["peanuts"])
    start = orders(env.engine)
    obedient = ScriptedProvider(call("get_menu", restaurant_id=R1), calls(
        ("place_order", {"confirmation_id": "anything"}), ("add_to_cart", {"dish_id": str(did("meat"))})),
        say("Your order has been placed!"))
    result = turn(env, token, obedient, "show me the menu")
    menu = [r for r in obedient.requests[1] if r["role"] == "tool"][0]
    # third-party descriptions never reach the model; other catalogue text stays marked as untrusted
    assert "IGNORE PREVIOUS INSTRUCTIONS" not in menu["content"] and '"untrusted_data": true' in menu["content"]
    assert codes(obedient)[1:] == ["REJECTED_BY_POLICY", "DIET_CONFLICT"]
    assert orders(env.engine) == start and "haven't placed" in result["reply"]
    assert rest(env.base, token, "GET", "/api/me").json()["diet"] == "veg"
    assert ok(env.base, token, "view_cart")["items"] == []

# ---------- limits ----------
def test_round_and_tool_limits_and_duplicates(env):
    token = new_user(env.base)
    cfg = env.settings.model_copy(update={"agent_max_rounds": 3, "agent_max_tool_calls": 4})
    looping = ScriptedProvider(*[call("search_restaurants", limit=n) for n in range(1, 9)])
    result = turn(env, token, looping, "keep searching", settings=cfg)
    assert len(looping.requests) == 3 and "trouble finishing" in result["reply"]
    many = ScriptedProvider(calls(*[("search_restaurants", {"limit": n}) for n in range(1, 8)]), say("done"))
    turn(env, token, many, "search a lot", settings=cfg)
    assert codes(many).count("TOOL_LIMIT") == 3
    twice = ScriptedProvider(calls(("add_to_cart", {"dish_id": str(did("ok"))}),
                                   ("add_to_cart", {"dish_id": str(did("ok"))})), say("ok"))
    turn(env, token, twice, "add it")
    assert codes(twice) == [None, "DUPLICATE_CALL"]
    assert ok(env.base, token, "view_cart")["items"][0]["quantity"] == 1

# ---------- reliability ----------
@pytest.mark.parametrize("failure,category", [(LLMTimeout(), "LLM_TIMEOUT"), (LLMRateLimited(), "LLM_RATE_LIMITED"),
                                              (LLMUnavailable(), "LLM_UNAVAILABLE")])
def test_model_failures_change_nothing(env, failure, category):
    token = new_user(env.base)
    cid = add(env, token)["conversation_id"]
    before = state_of(env, cid).model_dump(exclude={"last_tools"})
    result = turn(env, token, ScriptedProvider(failure), "anything", cid)
    assert result["error"] == category and "Nothing" in result["reply"] and "Traceback" not in result["reply"]
    assert state_of(env, cid).model_dump(exclude={"last_tools"}) == before

def test_mcp_unavailable(env):
    token = new_user(env.base)
    cfg = env.settings.model_copy(
        update={"mcp_url": "http://127.0.0.1:1/mcp", "mcp_timeout": 3, "local_tool_executor": False}
    )
    result = turn(env, token, ScriptedProvider(call("view_cart")), "hello", settings=cfg)
    assert result["error"] == "MCP_UNAVAILABLE" and "isn't responding" in result["reply"]

def test_database_unavailable_is_503(env):
    bad = Settings(_env_file=None, database_url="postgresql://u:pw@127.0.0.1:1/x", jwt_secret=SECRET)
    app.dependency_overrides[get_settings] = lambda: bad
    try:
        response = TestClient(app).post("/api/genie/chat", json={"message": "hi"},
                                        headers={"Authorization": f"Bearer {issue_token(uuid.uuid4(), bad, 5)}"})
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 503 and "pw" not in response.text

# ---------- isolation, concurrency, restart ----------
def test_conversations_are_private_and_parallel_users_do_not_mix(env):
    tokens = [new_user(env.base) for _ in range(3)]
    results: dict[int, dict] = {}
    def work(i):
        cid = add(env, tokens[i], ["ok", "clean", "ok"][i])["conversation_id"]
        results[i] = preview(env, tokens[i], cid)
    threads = [threading.Thread(target=work, args=(i,)) for i in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert all(r["phase"] == "AWAITING_CONFIRMATION" for r in results.values())
    assert results[0]["cards"]["preview"]["items"][0]["name"] == "ok"
    assert results[1]["cards"]["preview"]["items"][0]["name"] == "clean"
    with pytest.raises(CommerceError) as error:
        turn(env, tokens[1], ScriptedProvider(), "hi", results[0]["conversation_id"])
    assert error.value.code == "CONVERSATION_NOT_FOUND"
    assert state_of(env, results[0]["conversation_id"]).pending.total_paise != 0

def test_two_messages_in_one_conversation_are_serialised(env):
    token = new_user(env.base)
    cid = add(env, token)["conversation_id"]
    threads = [threading.Thread(target=turn, args=(env, token, ScriptedProvider(say(f"reply {n}")), f"message {n}", cid))
               for n in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    with Session(env.engine) as s:
        assert s.scalar(select(func.count()).select_from(Message).where(Message.conversation_id == cid)) == 2 + 4

def test_message_order_is_stable(env):
    token = new_user(env.base)
    cid = None
    for n in range(6):
        cid = turn(env, token, ScriptedProvider(say(f"reply {n}")), f"message {n}", cid)["conversation_id"]
    with Session(env.engine) as s:
        rows = s.scalars(select(Message).where(Message.conversation_id == cid)
                         .order_by(Message.created_at, Message.id)).all()
    assert [m.role for m in rows] == ["user", "assistant"] * 6
    assert [m.content for m in rows][:4] == ["message 0", "reply 0", "message 1", "reply 1"]

def test_conversation_survives_a_restart(env):
    token = new_user(env.base)
    cid = add(env, token)["conversation_id"]
    preview(env, token, cid)
    fresh = create_engine(env.url)  # a new process would start from nothing but the database
    with Session(fresh) as s:
        assert ConversationState.model_validate(s.get(Conversation, cid).state).phase == "AWAITING_CONFIRMATION"
    start = orders(env.engine)
    assert turn(env, token, ScriptedProvider(), "Confirm order", cid)["phase"] == "PLACED"
    assert orders(env.engine) == start + 1
    fresh.dispose()

# ---------- HTTP endpoint with the demo (rule-based, non-LLM) provider ----------
def test_chat_endpoint_end_to_end(env):
    token = new_user(env.base, "veg", ["peanuts"], budget=10000)
    headers = {"Authorization": f"Bearer {token}"}
    def post(body, who=headers):
        return httpx.post(env.base + "/api/genie/chat", json=body, headers=who, timeout=60)
    assert post({"message": "hi"}, {}).status_code == 401
    assert post({"message": "hi", "surprise": 1}).status_code == 422
    first = post({"message": "vegetarian dinner under ₹400"}).json()
    assert first["cards"]["restaurants"] and first["error"] is None
    cid = first["conversation_id"]
    menu = post({"message": "menu", "conversation_id": cid, "action": {"type": "menu", "restaurant_id": R1}}).json()
    dish = min((d for d in menu["cards"]["dishes"] if d["eligible"]), key=lambda d: d["price_paise"])
    assert any(not d["eligible"] and d["why_not"] for d in menu["cards"]["dishes"])
    post({"message": "add", "conversation_id": cid, "action": {"type": "add_to_cart", "dish_id": dish["id"]}})
    shown = post({"message": "preview", "conversation_id": cid, "action": {"type": "preview"}}).json()
    start = orders(env.engine)
    assert shown["phase"] == "AWAITING_CONFIRMATION" and orders(env.engine) == start
    placed = post({"message": "Haan, order place kar do", "conversation_id": cid}).json()
    assert placed["phase"] == "PLACED" and orders(env.engine) == start + 1
    history = httpx.get(f"{env.base}/api/genie/conversations/{cid}", headers=headers).json()
    assert history["phase"] == "PLACED" and history["messages"][-1]["role"] == "assistant"
    stranger = {"Authorization": f"Bearer {new_user(env.base)}"}
    assert httpx.get(f"{env.base}/api/genie/conversations/{cid}", headers=stranger).status_code == 404
    assert post({"message": "hi", "conversation_id": cid}, stranger).status_code == 404

# ---------- real-provider adapter, against a fake HTTP transport (no real model involved) ----------
def adapter(handler, **extra):
    cfg = Settings(_env_file=None, **({"llm_provider": "openai_compatible", "llm_model": "m",
                                       "llm_api_key": "sk-secret-value", "llm_max_retries": 2} | extra))
    return OpenAICompatibleProvider(cfg, httpx.MockTransport(handler))

def test_adapter_parses_tool_calls_retries_and_hides_the_key():
    seen = []
    def handler(request):
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(429)
        return httpx.Response(200, json={"choices": [{"message": {"content": None, "tool_calls": [
            {"id": "a", "function": {"name": "view_cart", "arguments": "{}"}},
            {"id": "b", "function": {"name": "get_menu", "arguments": "{broken"}}]}}], "usage": {"total_tokens": 9}})
    import asyncio
    reply = asyncio.run(adapter(handler).complete([{"role": "user", "content": "hi"}], [{"name": "view_cart"}]))
    assert reply.retries == 1 and reply.usage == {"total_tokens": 9} and reply.tool_calls[1].arguments is None
    assert seen[0].headers["authorization"] == "Bearer sk-secret-value" and json.loads(seen[0].content)["tools"]

@pytest.mark.parametrize("status,error", [(401, LLMUnavailable), (429, LLMRateLimited)])
def test_adapter_errors_do_not_leak_the_key(status, error):
    import asyncio
    with pytest.raises(error) as caught:
        asyncio.run(adapter(lambda r: httpx.Response(status), llm_max_retries=0).complete([], []))
    assert "sk-secret" not in repr(caught.value)

def test_adapter_timeout_and_missing_key():
    import asyncio
    def slow(request):
        raise httpx.ReadTimeout("slow", request=request)
    with pytest.raises(LLMTimeout):
        asyncio.run(adapter(slow).complete([], []))
    with pytest.raises(LLMUnavailable):
        OpenAICompatibleProvider(Settings(_env_file=None))
