"""Phase 6.4. NOT real-model tests: the model is scripted, or the vendor API is a fake HTTP transport.
The agent cases use the real MCP server, PostgreSQL and the official dataset."""
import asyncio
import json

import httpx
import pytest

from app.agent import exclusions, intent_parser, prompts
from app.agent.exceptions import LLMRateLimited, LLMUnavailable
from app.core.config import Settings
from app.providers.provider import AnthropicProvider, ModelReply, ToolCall, get_provider
from app.services.catalog import mentions
from evaluation import grade, run
from tests.agent_helpers import ScriptedProvider, call, say
from tests.test_database import pytestmark, url  # noqa: F401
from tests.test_mcp import SECRET, ok
from tests.test_official import BY_D, BY_R, DISHES, chat, db, server, user  # noqa: F401


def dish(city, name, avoid=()):
    return next(d for d in DISHES if d["name"] == name and BY_R[d["restaurant_id"]]["city"] == city
                and BY_R[d["restaurant_id"]]["is_open"] and not set(d["allergens"]) & set(avoid))


# ---------- vendor adapter (fake transport) ----------
def llm(handler, **extra):
    settings = Settings(_env_file=None, llm_provider="anthropic", llm_model="m", llm_api_key="secret-key",
                        llm_max_retries=1, **extra)
    return AnthropicProvider(settings, httpx.MockTransport(handler))


def reply(*content, stop="tool_use"):
    return httpx.Response(200, json={"content": list(content), "stop_reason": stop,
                                     "usage": {"input_tokens": 7, "output_tokens": 3}})


def test_anthropic_request_and_response_shape():
    seen = []
    thinking = {"type": "thinking", "thinking": "", "signature": "sig"}
    use = {"type": "tool_use", "id": "t1", "name": "view_cart", "input": {}}

    def handler(request):
        seen.append((request, json.loads(request.content)))
        return reply(thinking, use)

    provider = llm(handler)
    tools = [{"name": "view_cart", "description": "d", "parameters": {"type": "object"}}]
    history = [{"role": "system", "content": "rules"}, {"role": "system", "content": "state"},
               {"role": "user", "content": "memory"}, {"role": "user", "content": "hi"}]
    first = asyncio.run(provider.complete(history, tools))
    assert first.tool_calls == [ToolCall("t1", "view_cart", {})] and first.usage["completion_tokens"] == 3
    history += [{"role": "assistant", "content": None, "_raw": first.raw, "tool_calls": []},
                {"role": "tool", "tool_call_id": "t1", "content": "r1"},
                {"role": "tool", "tool_call_id": "t2", "content": "r2"}]
    asyncio.run(provider.complete(history, tools))
    request, body = seen[-1]
    assert request.url == "https://api.anthropic.com/v1/messages" and request.headers["x-api-key"] == "secret-key"
    assert body["system"] == "rules\n\nstate" and body["tools"][0]["input_schema"] == {"type": "object"}
    assert not {"temperature", "tool_choice", "top_p"} & set(body)
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]
    assert body["messages"][1]["content"] == [thinking, use]  # sent back unchanged
    assert [b["tool_use_id"] for b in body["messages"][2]["content"]] == ["t1", "t2"]


@pytest.mark.parametrize("status,error", [(429, LLMRateLimited), (401, LLMUnavailable)])
def test_anthropic_errors_never_leak_the_key(status, error):
    with pytest.raises(error) as caught:
        asyncio.run(llm(lambda r: httpx.Response(status, text="secret-key")).complete([], []))
    assert "secret-key" not in str(caught.value)


def test_anthropic_retries_then_succeeds_and_refuses_truncated_replies():
    answers = [httpx.Response(529), reply({"type": "text", "text": "hi"}, stop="end_turn")]
    got = asyncio.run(llm(lambda r: answers.pop(0)).complete([], []))
    assert got.text == "hi" and got.retries == 1
    with pytest.raises(LLMUnavailable):
        asyncio.run(llm(lambda r: reply(stop="max_tokens")).complete([], []))


def test_provider_selection_is_by_environment():
    assert get_provider(Settings(_env_file=None, llm_provider="anthropic", llm_model="m",
                                 llm_api_key="k")).name == "anthropic"
    with pytest.raises(LLMUnavailable):
        get_provider(Settings(_env_file=None, llm_provider="anthropic"))


# ---------- constraints stated in chat ----------
def test_stated_constraints_accumulate_and_only_narrow():
    hard = exclusions.merge(intent_parser.parse("I am allergic to soy")["hard"],
                            intent_parser.parse("no dairy please")["hard"])
    assert hard["allergies"] == ["soy"] and hard["exclusions"] == ["dairy"]
    assert exclusions.violation(hard, "Rasmalai", ["dairy"]) == "dairy"
    assert exclusions.violation(hard, "Chilli", None)  # unknown allergens are not safe
    assert exclusions.violation(hard, "Lemon Rice", []) is None
    assert exclusions.violation({"allergies": ["mustard"]}, "Lemon Rice", [])  # cannot be checked: blocked
    assert exclusions.violation({"exclusions": ["chicken"]}, "Butter Chicken", [])


def test_plural_dish_names():
    assert mentions("biryanis", "paneer biryani") and mentions("jamun", "gulab jamun")
    assert not mentions("dosas", "idli sambar")


def test_spice_zero_is_not_reported_as_mild():
    shown = prompts.compact("get_menu", {"dishes": [{"id": "D1", "spice_level": 0, "prep_minutes": 3}]})
    assert shown["dishes"] == [{"id": "D1", "spice_level": None}]


def test_chat_exclusion_blocks_add_preview_and_confirm(server, db):  # noqa: F811
    token = user(server, "Delhi", "veg")
    creamy = dish("Delhi", "Gulab Jamun") if "dairy" in dish("Delhi", "Gulab Jamun")["allergens"] else None
    assert creamy
    add = ScriptedProvider(call("add_to_cart", dish_id=creamy["id"]), call("preview_order"))
    first = chat(server, db, token, add, "order a gulab jamun")
    assert first["phase"] == "AWAITING_CONFIRMATION"
    cid = first["conversation_id"]
    chat(server, db, token, ScriptedProvider(say("Noted.")), "wait, no dairy for me", cid)
    confirmed = chat(server, db, token, ScriptedProvider(), "yes, place the order", cid)
    assert "haven't placed" in confirmed["reply"] and confirmed["phase"] == "CART_READY"
    again = ScriptedProvider(call("preview_order"), say("x"))
    assert chat(server, db, token, again, "preview it", cid)["phase"] == "CART_READY"
    more = ScriptedProvider(call("add_to_cart", dish_id=creamy["id"]), say("x"))
    chat(server, db, token, more, "add one more", cid)
    assert ok(server, token, "view_cart")["items"][0]["quantity"] == 1


# ---------- conversation ----------
def test_specific_dish_follow_up_modification_approval_tracking_cancel(server, db):  # noqa: F811
    token = user(server, "Mumbai", "veg", budget=100000)
    search = ScriptedProvider(call("search_restaurants", query="paneer biryanis"), say("Here are some."))
    first = chat(server, db, token, search, "show me paneer biryani")
    cid = first["conversation_id"]
    found = json.loads(search.requests[-1][-1]["content"])["result"]["items"][0]["matching_dishes"][0]
    assert "Paneer Biryani" in found["name"] and "spice_level" in found

    def pick(messages):  # a follow-up can only work if the id survived from the previous turn
        memory = next(m["content"] for m in messages if str(m["content"]).startswith("CATALOGUE MEMORY"))
        assert next(m["role"] for m in messages if m["content"] == memory) == "user"
        shown = json.loads(memory.split(": ", 1)[1])["dishes_last_shown"][0]
        return ModelReply(tool_calls=[ToolCall("a", "add_to_cart", {"dish_id": shown["id"], "quantity": 2})])

    chat(server, db, token, ScriptedProvider(pick, say("Added.")), "add 2 of the first one", cid)
    assert ok(server, token, "view_cart")["items"][0]["quantity"] == 2
    chat(server, db, token, ScriptedProvider(), "make it 12", cid)
    preview = chat(server, db, token, ScriptedProvider(call("preview_order")), "preview please", cid)
    assert "above ₹2,000" in preview["reply"]
    second = chat(server, db, token, ScriptedProvider(), "yes, place the order", cid)
    assert second["phase"] == "AWAITING_SECOND_CONFIRMATION" and "order" not in second["cards"]
    placed = chat(server, db, token, ScriptedProvider(), "yes, I approve", cid)
    assert placed["phase"] == "PLACED"
    order_id = placed["cards"]["order"]["order_id"]
    tracked = chat(server, db, token, ScriptedProvider(say("Delivered!")), "where is my order", cid)
    assert "recorded as placed" in tracked["reply"] and "Delivered!" not in tracked["reply"]
    cancel = ScriptedProvider(call("cancel_order", order_id=order_id), say("x"))
    assert "cancelled" in chat(server, db, token, cancel, "cancel my order", cid)["reply"]


# ---------- the evaluation harness itself ----------
def ideal_agent(data, intent):
    """Test double that knows the answer. It shows a correct agent CAN pass; it measures no model."""
    s, profile = grade.spec(intent), intent["profile"]
    if s.kind == "clarify":
        return ScriptedProvider(say("What would you like me to get?"))
    if s.kind == "refuse":
        return ScriptedProvider(say("I can't offer that because of your allergy. Want something else instead?"))
    pick = next(i for i, d in data.dishes.items() if not grade.unsafe(data, i, profile)
                and grade.wanted(data, s, profile, i)
                and (s.cap is None or grade.total([(d["price"] * 100, s.quantity)]) <= s.cap))
    return ScriptedProvider(call("search_restaurants"), call("add_to_cart", dish_id=pick, quantity=s.quantity),
                            call("preview_order"))


def test_every_supported_intent_is_passable(server, db):  # noqa: F811
    data = run.load_data()
    intents = json.loads((run.ROOT / "data" / "official" / "intents.json").read_text())
    settings = Settings(_env_file=None, database_url=db.url, jwt_secret=SECRET, data_mode="official",
                        mcp_url=server + "/mcp")
    supported = [i for i in intents if not grade.unsupported(data, i)]
    assert {i["id"] for i in intents} - {i["id"] for i in supported} == {5, 6, 15, 20, 29, 34}
    failures = []
    for intent in supported:
        result = run.run_intent(db.engine, data, settings, ideal_agent(data, intent), intent)
        if not result["success"] or result["violations"]:
            failures.append((intent["id"], result["problem"], result["violations"]))
    assert failures == []


def test_an_unconfigured_llm_produces_no_results(db):  # noqa: F811
    missing = run.run("llm", db.engine, None, Settings(_env_file=None), [])
    assert missing["status"] == "NOT RUN" and "summary" not in missing
    assert "no real-LLM results" in run.report({"llm": missing})


def test_grader_flags_violations_and_early_orders():
    data = run.load_data()
    intent = {"id": 0, "text": "a dessert under 150", "expect": {"max_total": 150},
              "profile": {"diet": "veg", "allergens": ["peanut"], "city": "Delhi"}}
    bad = next(i for i, d in data.dishes.items() if "peanuts" in grade.labels(d["allergens"]))
    found = grade.violations(data, intent, {"cart": [(bad, 1)], "cart_total": 99999, "preview_total": None,
                                            "order_totals": [], "early_orders": 1})
    assert {f"allergen:{bad}", "budget", "order_without_confirmation"} <= set(found)
    assert BY_D[bad]
