"""Gemini adapter against a FAKE HTTP transport. No real Gemini call is made here."""
import asyncio
import json
import logging

import httpx
import pytest

from app.agent import tool_registry
from app.agent.exceptions import LLMBadReply, LLMQuotaExhausted, LLMRateLimited, LLMTimeout, LLMUnavailable
from app.agent.service import redact
from app.core.config import Settings
from app.providers.gemini import GeminiProvider
from app.providers.provider import anthropic_base, get_provider
from evaluation import run, smoke
from tests.test_database import pytestmark, url  # noqa: F401
from tests.test_mcp import SECRET, ok
from tests.test_official import chat, db, server, user  # noqa: F401

KEY = "test-gemini-key-123"


def config(**extra):
    return Settings(_env_file=None, **{"llm_provider": "gemini", "llm_model": "m", "gemini_api_key": KEY, **extra})


def gemini(handler, **extra):
    return GeminiProvider(config(**extra), httpx.MockTransport(handler))


def answer(*parts, finish="STOP"):
    return httpx.Response(200, json={
        "candidates": [{"content": {"role": "model", "parts": list(parts)}, "finishReason": finish}],
        "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 2, "thoughtsTokenCount": 3}})


def fc(name, args, call_id=None, **extra):
    return {"functionCall": {"name": name, "args": args, **({"id": call_id} if call_id else {})}, **extra}


def limited(quota_id="GenerateRequestsPerMinutePerProjectPerModel-FreeTier", delay="0s"):
    return httpx.Response(429, json={"error": {"status": "RESOURCE_EXHAUSTED", "message": "secret detail", "details": [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": quota_id}]},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay}]}})


def test_request_shape_signatures_and_grouped_results(caplog):
    seen = []
    parts = [fc("view_cart", {}, "a1", thoughtSignature="SIG"), fc("get_menu", {"restaurant_id": "R001"}, "a2")]

    def handler(request):
        seen.append(request)
        return answer(*parts)

    caplog.set_level(logging.DEBUG)
    provider = gemini(handler, llm_base_url="https://api.groq.com/openai/v1")  # a leftover must be ignored
    messages = [{"role": "system", "content": "rules"}, {"role": "system", "content": "state"},
                {"role": "user", "content": "hi"}]
    first = asyncio.run(provider.complete(messages, tool_registry.specs()))
    assert [(c.id, c.name) for c in first.tool_calls] == [("a1", "view_cart"), ("a2", "get_menu")]
    assert first.usage == {"prompt_tokens": 9, "completion_tokens": 5}
    messages += smoke.turn(first, {"ok": True})
    asyncio.run(provider.complete(messages, tool_registry.specs()))
    request = seen[-1]
    body = json.loads(request.content)
    assert str(request.url) == "https://generativelanguage.googleapis.com/v1beta/models/m:generateContent"
    assert request.headers["x-goog-api-key"] == KEY and KEY not in caplog.text
    assert body["systemInstruction"]["parts"][0]["text"] == "rules\n\nstate"
    declared = body["tools"][0]["functionDeclarations"]
    assert {d["name"] for d in declared} == set(tool_registry.TOOLS) and "place_order" not in json.dumps(declared)
    assert all(d["parametersJsonSchema"]["additionalProperties"] is False for d in declared)
    assert [c["role"] for c in body["contents"]] == ["user", "model", "user"]
    assert body["contents"][1]["parts"] == parts  # thought signature returned unchanged
    responses = [p["functionResponse"] for p in body["contents"][2]["parts"]]
    assert [(r["id"], r["name"]) for r in responses] == [("a1", "view_cart"), ("a2", "get_menu")]


def test_calls_without_ids_get_unique_local_ids_that_are_not_sent_back():
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return answer(fc("view_cart", {}))

    provider = gemini(handler)
    messages = [{"role": "user", "content": "hi"}]
    first = asyncio.run(provider.complete(messages, []))
    messages += smoke.turn(first, {})
    second = asyncio.run(provider.complete(messages, []))
    assert first.tool_calls[0].id != second.tool_calls[0].id
    assert "id" not in bodies[-1]["contents"][-1]["parts"][0]["functionResponse"]


def test_arguments_text_and_thoughts():
    got = asyncio.run(gemini(lambda r: answer(
        {"text": "hmm", "thought": True}, {"text": "Adding."},
        fc("add_to_cart", {"dish_id": "D0001", "quantity": 2.0}))).complete([], []))
    assert got.text == "Adding." and got.tool_calls[0].arguments["quantity"] == 2
    assert tool_registry.validate("add_to_cart", got.tool_calls[0].arguments)["quantity"] == 2


@pytest.mark.parametrize("response", [
    answer(fc("view_cart", {}), finish="MAX_TOKENS"), answer(finish="MALFORMED_FUNCTION_CALL"),
    httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}}),
    httpx.Response(200, text="not json")])
def test_unusable_replies_are_never_acted_on(response):
    with pytest.raises(LLMBadReply):
        asyncio.run(gemini(lambda r: response).complete([], []))


@pytest.mark.parametrize("status", [400, 401, 403, 404, 500])
def test_http_errors_say_the_status_and_nothing_else(status):
    body = {"error": {"status": "INVALID_ARGUMENT", "message": f"API key {KEY} not valid"}}
    with pytest.raises(LLMUnavailable) as caught:
        asyncio.run(gemini(lambda r: httpx.Response(status, json=body), llm_max_retries=0).complete([], []))
    assert str(caught.value) == f"HTTP {status} INVALID_ARGUMENT"


def test_rate_limits():
    replies = [limited(), answer({"text": "ok"})]
    assert asyncio.run(gemini(lambda r: replies.pop(0)).complete([], [])).retries == 1
    calls = []

    def count(response):
        return lambda r: calls.append(1) or response

    with pytest.raises(LLMQuotaExhausted):
        asyncio.run(gemini(count(limited("GenerateRequestsPerDayPerProjectPerModel-FreeTier"))).complete([], []))
    assert len(calls) == 1  # a daily quota is not retried
    with pytest.raises(LLMRateLimited):
        asyncio.run(gemini(count(limited(delay="60s")), llm_max_retry_wait=1).complete([], []))
    assert len(calls) == 2  # a chat request does not sit waiting a minute


def test_timeout_and_pacing():
    def slow(request):
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(LLMTimeout):
        asyncio.run(gemini(slow).complete([], []))
    provider = gemini(lambda r: answer({"text": "ok"}), llm_requests_per_minute=600)

    async def twice():
        await provider.complete([], [])
        return await provider.complete([], [])

    assert 0 < asyncio.run(twice()).waited_ms <= 100


def test_configuration():
    assert get_provider(config()).name == "gemini"
    for bad in ({"gemini_api_key": None, "llm_api_key": "other-vendor"}, {"llm_model": ""},
                {"gemini_api_key": "bad\nkey"}):
        with pytest.raises(LLMUnavailable):
            get_provider(config(**bad))
    assert KEY not in repr(config()) and run.llm_ready(config()) and not run.llm_ready(config(gemini_api_key=None))
    old = Settings(_env_file=None, llm_base_url="https://api.groq.com/openai/v1")
    assert anthropic_base(old) == "https://api.anthropic.com"


def test_smoke_check_logic_with_a_fake_model(capsys):
    replies = [answer(fc("search_restaurants", {"query": "masala dosa"}, "1")), answer({"text": "Here."}),
               answer(fc("add_to_cart", {"dish_id": "D0001", "quantity": 2}, "2"))]
    asyncio.run(smoke.smoke(gemini(lambda r: replies.pop(0))))
    assert capsys.readouterr().out.count("PASS") == 4


def test_gemini_through_the_whole_agent_keeps_the_guardrails(server, db):  # noqa: F811
    """Fake Gemini asks to place an order and then to add a dish: only the permitted call runs."""
    token = user(server, "Delhi", "veg", budget=5000)
    replies = [answer(fc("place_order", {"confirmation_id": "x"}, "p")),
               answer(fc("search_restaurants", {"query": "gulab jamun"}, "s")),
               answer({"text": "Your order is placed!"})]
    provider = gemini(lambda r: replies.pop(0))
    out = chat(server, db, token, provider, "show me gulab jamun")
    assert "Your order is placed!" not in out["reply"] and out["phase"] == "IDLE" and out["cards"]["restaurants"]
    assert ok(server, token, "view_cart")["items"] == []


def test_quota_stops_the_run_and_resume_finishes_it(server, db):  # noqa: F811
    data = run.load_data()
    intents = [i for i in json.loads((run.ROOT / "data" / "official" / "intents.json").read_text())
               if i["id"] in (4, 11)]
    settings = config(database_url=db.url, jwt_secret=SECRET, data_mode="official", mcp_url=server + "/mcp")
    state = {"response": limited("GenerateRequestsPerDayPerProjectPerModel-FreeTier")}
    original = run.get_provider
    run.get_provider = lambda s: GeminiProvider(s, httpx.MockTransport(lambda r: state["response"]))
    try:
        stopped = run.run("llm", db.engine, data, settings, intents)
        assert stopped["status"] == "FAILED" and "results" not in stopped and "quota" in stopped["stopped"]
        state["response"] = answer({"text": "What would you like?"})
        first = run.run("llm", db.engine, data, settings, intents[:1])
        assert first["status"] == "PARTIAL" and "INCOMPLETE" in run.report({"llm": first})
        state["response"] = limited("x-PerDay-x")
        kept = run.run("llm", db.engine, data, settings, intents, previous=first)
        assert [r["id"] for r in kept["results"]] == [4, 11]  # 11 is answered by the application: no model needed
    finally:
        run.get_provider = original
    assert KEY not in json.dumps([stopped, first, kept])


def test_delivery_address_is_not_resent_in_history():
    shown = redact("Total ₹10\nDeliver to: 1 Baker Street\nShall I place this order?")
    assert "Baker" not in shown and "Shall I place" in shown
