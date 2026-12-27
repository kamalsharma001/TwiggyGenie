"""Provider-agnostic model interface. One method keeps orchestration independent of any vendor:
complete(system, messages, tools) -> ModelReply (text and/or tool calls, usage)."""
import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from app.agent import query_processor as qp
from app.agent.exceptions import LLMRateLimited, LLMTimeout, LLMUnavailable
from app.agent.policy import is_cancel_request
from app.core.config import Settings


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: Any

@dataclass
class ModelReply:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    retries: int = 0
    raw: list[dict[str, Any]] | None = None  # vendor blocks that must be sent back unchanged in this turn
    waited_ms: int = 0  # time spent on rate-limit pacing and backoff, not on the model

class LLMProvider(Protocol):
    name: str
    model: str

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelReply: ...

def known_orders(messages: list[dict[str, Any]]) -> list[str]:
    state = next((str(m["content"]) for m in messages
                  if m["role"] == "system" and str(m["content"]).startswith("APPLICATION STATE")), "")
    return list(json.loads(state.split("\n", 1)[1]).get("order_ids_oldest_first", [])) if state else []

OPENAI_BASE = "https://api.groq.com/openai/v1"
ANTHROPIC_BASE = "https://api.anthropic.com"

def _app_state(messages: list[dict[str, Any]]) -> dict[str, Any]:
    raw = next((str(m["content"]) for m in messages
                if m["role"] == "system" and str(m["content"]).startswith("APPLICATION STATE")), "")
    if not raw or "\n" not in raw:
        return {}
    try:
        return dict(json.loads(raw.split("\n", 1)[1]))
    except (ValueError, TypeError):
        return {}


def _shown_dishes(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for m in reversed(messages):
        text = str(m.get("content") or "")
        if m.get("role") == "user" and text.startswith("CATALOGUE MEMORY"):
            try:
                block = json.loads(text.split(": ", 1)[1])
                return list(block.get("dishes_last_shown") or [])
            except (ValueError, IndexError, TypeError):
                return []
    return []


def _rupees(paise: int) -> str:
    rupees, rest = divmod(int(paise), 100)
    return f"₹{rupees:,}" if rest == 0 else f"₹{rupees:,}.{rest:02d}"

_extract_cuisine = qp.extract_cuisine
_extract_qty = qp.extract_qty
_extract_query = qp.extract_query
_is_availability_question = qp.is_availability_question
_dish_matches_query = qp.dish_matches_query

class DemoProvider:
    """Rule-based stand-in so the UI runs without an API key. It is NOT a language model."""
    name, model = "demo", "rules"

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelReply:
        last = messages[-1]
        user_msg = next((str(m["content"]) for m in reversed(messages) if m["role"] == "user"
                         and not str(m["content"]).startswith("CATALOGUE MEMORY")), "")
        text = user_msg.lower()
        if last["role"] == "tool":
            payload = json.loads(last["content"]).get("result", {})
            prev_call = next((m for m in reversed(messages) if m["role"] == "assistant" and m.get("tool_calls")), None)
            called_name = prev_call["tool_calls"][0]["function"]["name"] if prev_call else ""
            called_args: dict[str, Any] = {}
            if prev_call:
                try:
                    called_args = json.loads(prev_call["tool_calls"][0]["function"].get("arguments") or "{}")
                except ValueError:
                    called_args = {}
            if "error" in payload:
                code = str(payload["error"].get("code", "ERROR"))
                return ModelReply(
                    f"I couldn't check the catalogue right now because the search failed "
                    f"({code.replace('_', ' ').lower()}). Please try again."
                )
            if called_name == "search_restaurants":
                items = payload.get("items") or []
                searched_query = str(called_args.get("query") or "").strip()
                if not items and searched_query:
                    # Try once without the dish query to suggest real available alternatives in the same city.
                    already_retried = sum(
                        1 for m in messages if m["role"] == "assistant"
                        and any(c["function"]["name"] == "search_restaurants" for c in (m.get("tool_calls") or []))
                    ) > 1
                    if not already_retried:
                        fallback_args: dict[str, Any] = {"sort": "rating", "limit": 5}
                        if called_args.get("city"):
                            fallback_args["city"] = called_args["city"]
                        if called_args.get("vegetarian_only"):
                            fallback_args["vegetarian_only"] = True
                        return ModelReply(tool_calls=[ToolCall("d2", "search_restaurants", fallback_args)])
                    return ModelReply(
                        f"I couldn't find '{searched_query}' among currently eligible dishes in this city. "
                        "Try another dish or browse Discover for more options."
                    )
                if items:
                    dishes = [d for r in items[:6] for d in (r.get("matching_dishes") or [])[:4]]
                    was_fallback = any(
                        m["role"] == "assistant"
                        and any(c["function"]["name"] == "search_restaurants"
                                and '"query"' in c["function"].get("arguments", "")
                                for c in (m.get("tool_calls") or []))
                        for m in messages
                    ) and not searched_query
                    if dishes:
                        shown_summary = "; ".join(
                            f"{d['name']} at {d.get('restaurant_name') or 'restaurant'} ({_rupees(d['price_paise'])})"
                            for d in dishes[:5]
                        )
                        if _is_availability_question(text):
                            lead = f"Yes! {dishes[0]['name'].split(' (')[0]} is available."
                        else:
                            lead = f"I found {len(dishes)} matching dish options:"
                        return ModelReply(
                            f"{lead} {shown_summary}. "
                            "Tap Add on a dish card or tell me which one to add, for example 'add the cheapest one'."
                        )
                    names = ", ".join(i["name"] for i in items[:4])
                    if was_fallback:
                        return ModelReply(
                            f"That dish isn't available right now in this city. Here are available alternatives "
                            f"you can explore: {names}. Tap Menu on any card to pick a dish."
                        )
                    return ModelReply(
                        f"I found {payload.get('total', len(items))} open options: {names}. "
                        "Tap Menu on a card to browse dishes, or name a dish to search across restaurants."
                    )
                return ModelReply("I couldn't find a match in this city. Try a different dish, budget, or cuisine.")
            return ModelReply("Done.")

        if is_cancel_request(text) and (orders := known_orders(messages)):
            return ModelReply(tool_calls=[ToolCall("d1", "cancel_order", {"order_id": orders[-1]})])
        if any(k in text for k in ("preview", "checkout", "proceed to checkout")):
            return ModelReply(tool_calls=[ToolCall("d1", "preview_order", {})])
        if "cart" in text and not any(k in text for k in ("add ", "get ", "order ")):
            return ModelReply(tool_calls=[ToolCall("d1", "view_cart", {})])

        shown = _shown_dishes(messages)
        wants_add = bool(re.search(r"\b(add|get|pick|select|choose|take)\b", text))
        if shown and ("cheapest" in text or "lowest price" in text):
            best = min(shown, key=lambda d: int(d.get("price_paise") or 0))
            if wants_add:
                return ModelReply(tool_calls=[ToolCall("d1", "add_to_cart", {
                    "dish_id": best["id"], "quantity": _extract_qty(text),
                })])
            return ModelReply(
                f"The cheapest match is {best['name']} from {best.get('restaurant', 'the listed restaurant')} "
                f"at {_rupees(int(best['price_paise']))}. Say 'add it' or tap Add on the card to put it in your cart."
            )
        if shown and wants_add:
            for pos, word in ((1, "first"), (2, "second"), (3, "third"), (4, "fourth"), (5, "fifth")):
                if word in text and pos <= len(shown):
                    pick = shown[pos - 1]
                    return ModelReply(tool_calls=[ToolCall("d1", "add_to_cart", {
                        "dish_id": pick["id"], "quantity": _extract_qty(text),
                    })])
            if re.search(r"\b(add|get|take)\s+(it|that|this)\b", text):
                pick = shown[0]
                return ModelReply(tool_calls=[ToolCall("d1", "add_to_cart", {
                    "dish_id": pick["id"], "quantity": _extract_qty(text),
                })])
            q_match = _extract_query(text)
            if q_match:
                matched = [d for d in shown if _dish_matches_query(d.get("name", ""), q_match)]
                if matched:
                    pick = matched[0]
                    return ModelReply(tool_calls=[ToolCall("d1", "add_to_cart", {
                        "dish_id": pick["id"], "quantity": _extract_qty(text),
                    })])

        # Fresh MCP search across restaurants in the selected city.
        state = _app_state(messages)
        hints_soft = (state.get("hints_from_latest_user_message") or {}).get("soft") or {}
        parsed = qp.analyze(user_msg, has_shown_dishes=bool(shown))
        args = parsed.search_args(city=hints_soft.get("selected_city"), limit=8)
        return ModelReply(tool_calls=[ToolCall("d1", "search_restaurants", args)])

class OpenAICompatibleProvider:
    """Chat-completions with tool calling (Groq, OpenAI, Gemini's compatibility endpoint, others).
    NOT verified against a real model in this project: no credentials were available."""
    name = "openai_compatible"

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        if settings.llm_api_key is None or not settings.llm_model:
            raise LLMUnavailable("LLM_API_KEY and LLM_MODEL are required")
        self.settings, self.model, self.transport = settings, settings.llm_model, transport

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelReply:
        s = self.settings
        body = {"model": self.model, "messages": messages, "temperature": 0,
                "tools": [{"type": "function", "function": t} for t in tools]}
        headers = {"Authorization": f"Bearer {s.llm_api_key.get_secret_value()}"}  # type: ignore[union-attr]
        retries = 0
        while True:
            try:
                async with httpx.AsyncClient(timeout=s.llm_timeout, transport=self.transport) as http:
                    response = await http.post(f"{(s.llm_base_url or OPENAI_BASE).rstrip('/')}/chat/completions",
                                               json=body, headers=headers)
            except httpx.TimeoutException:
                raise LLMTimeout from None
            except httpx.HTTPError:
                raise LLMUnavailable from None
            if response.status_code in (429, 500, 502, 503, 504) and retries < s.llm_max_retries:
                retries += 1
                await asyncio.sleep(min(2 ** retries * 0.25, 2))
                continue
            if response.status_code == 429:
                raise LLMRateLimited
            if response.status_code != 200:
                raise LLMUnavailable
            break
        message = response.json()["choices"][0]["message"]
        calls: list[ToolCall] = []
        for c in message.get("tool_calls") or []:
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = None  # rejected later as malformed arguments
            calls.append(ToolCall(c.get("id", f"call{len(calls)}"), c["function"]["name"], args))
        usage = response.json().get("usage") or {}
        return ModelReply(message.get("content") or "", calls,
                          {k: v for k, v in usage.items() if isinstance(v, int)}, retries)

def anthropic_messages(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Translate the orchestrator's chat-completions shape into (system, Messages API messages)."""
    system = "\n\n".join(str(m["content"]) for m in messages if m["role"] == "system")
    out: list[dict[str, Any]] = []
    for m in messages:
        if m["role"] == "system":
            continue
        role, blocks = m["role"], []
        if role == "tool":
            role = "user"
            blocks = [{"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]}]
        elif m.get("_raw"):
            blocks = list(m["_raw"])
        else:
            if m.get("content"):
                blocks.append({"type": "text", "text": m["content"]})
            for c in m.get("tool_calls") or []:
                blocks.append({"type": "tool_use", "id": c["id"], "name": c["function"]["name"],
                               "input": json.loads(c["function"]["arguments"]) or {}})
        if not blocks:
            continue
        if out and out[-1]["role"] == role:  # all results of one round go back in one user message
            out[-1]["content"] += blocks
        else:
            out.append({"role": role, "content": blocks})
    return system, out

def anthropic_base(settings: Settings) -> str:
    """Older .env files carried the Groq URL: never send an Anthropic key there."""
    url = settings.llm_base_url
    return ANTHROPIC_BASE if not url or "api.groq.com" in url else url

class AnthropicProvider:
    """Claude Messages API with tool use, over httpx (no SDK dependency).
    No sampling parameters and no forced tool choice: current models reject them."""
    name = "anthropic"

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        if settings.llm_api_key is None or not settings.llm_model:
            raise LLMUnavailable("LLM_API_KEY and LLM_MODEL are required")
        self.settings, self.model, self.transport = settings, settings.llm_model, transport

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelReply:
        s = self.settings
        system, turns = anthropic_messages(messages)
        body = {"model": self.model, "max_tokens": s.llm_max_tokens, "system": system, "messages": turns,
                "tools": [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
                          for t in tools]}
        headers = {"x-api-key": s.llm_api_key.get_secret_value(),  # type: ignore[union-attr]
                   "anthropic-version": "2023-06-01"}
        url = f"{anthropic_base(s).rstrip('/')}/v1/messages"
        retries = 0
        while True:
            try:
                async with httpx.AsyncClient(timeout=s.llm_timeout, transport=self.transport) as http:
                    response = await http.post(url, json=body, headers=headers)
            except httpx.TimeoutException:
                raise LLMTimeout from None
            except httpx.HTTPError:
                raise LLMUnavailable from None
            if response.status_code in (429, 500, 502, 503, 504, 529) and retries < s.llm_max_retries:
                retries += 1
                await asyncio.sleep(min(2 ** retries * 0.25, 2))
                continue
            if response.status_code == 429:
                raise LLMRateLimited
            if response.status_code != 200:
                raise LLMUnavailable(f"HTTP {response.status_code}")  # status only: never the body
            break
        data = response.json()
        if data.get("stop_reason") == "max_tokens":
            raise LLMUnavailable("reply truncated")  # never act on a half-written tool call
        content = data.get("content") or []
        usage = data.get("usage") or {}
        return ModelReply(
            "".join(b.get("text", "") for b in content if b.get("type") == "text"),
            [ToolCall(b["id"], b["name"], b.get("input")) for b in content if b.get("type") == "tool_use"],
            {"prompt_tokens": sum(usage.get(k) or 0 for k in (
                "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")),
             "completion_tokens": usage.get("output_tokens") or 0},
            retries, content)

def get_provider(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "gemini":
        from app.providers.gemini import GeminiProvider  # imports this module
        return GeminiProvider(settings)
    if settings.llm_provider == "demo":
        return DemoProvider()
    if settings.llm_provider == "openai_compatible":
        return OpenAICompatibleProvider(settings)
    if settings.llm_provider == "anthropic":
        return AnthropicProvider(settings)
    raise LLMUnavailable(f"unknown LLM_PROVIDER {settings.llm_provider!r}")

def timed(start: float) -> int:
    return int((time.monotonic() - start) * 1000)
