"""Google Gemini, native generateContent API over httpx (no SDK dependency).

Native rather than the OpenAI-compatible endpoint because Gemini 3 requires the thought signature on each
function call to be returned with the result. The model's parts are kept and sent back unchanged.

The key travels only in the x-goog-api-key header, never in a URL, and error messages carry only status codes.
LLM_BASE_URL is deliberately not used, so a leftover value cannot send the Gemini key to another vendor."""
import asyncio
import json
import time
from typing import Any

import httpx

from app.agent.exceptions import LLMBadReply, LLMQuotaExhausted, LLMRateLimited, LLMTimeout, LLMUnavailable
from app.core.config import Settings
from app.providers.provider import ModelReply, ToolCall

LOCAL_ID = "local-"  # our own id when the API sends none: never sent back


def whole_numbers(value: Any) -> Any:
    """2.0 -> 2. Tool arguments are strict integers."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {k: whole_numbers(v) for k, v in value.items()}
    return [whole_numbers(v) for v in value] if isinstance(value, list) else value


def contents(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Translate the orchestrator's chat-completions shape into (system text, Gemini contents)."""
    system = "\n\n".join(str(m["content"]) for m in messages if m["role"] == "system")
    out: list[dict[str, Any]] = []
    names: dict[str, str] = {}
    for m in messages:
        role, parts = "user", []
        if m["role"] == "system":
            continue
        if m["role"] == "assistant":
            role = "model"
            for c in m.get("tool_calls") or []:
                names[c["id"]] = c["function"]["name"]
            if m.get("_raw"):
                parts = list(m["_raw"])
            else:
                if m.get("content"):
                    parts.append({"text": m["content"]})
                parts += [{"functionCall": {"name": c["function"]["name"],
                                            "args": json.loads(c["function"]["arguments"]) or {}}}
                          for c in m.get("tool_calls") or []]
        elif m["role"] == "tool":
            call_id = m["tool_call_id"]
            response = {"name": names[call_id], "response": json.loads(m["content"])}
            if not call_id.startswith(LOCAL_ID):
                response["id"] = call_id
            parts = [{"functionResponse": response}]
        else:
            parts = [{"text": m["content"]}]
        if not parts:
            continue
        if out and out[-1]["role"] == role:  # every result of one round goes back in one turn
            out[-1]["parts"] += parts
        else:
            out.append({"role": role, "parts": parts})
    return system, out


def quota_details(response: httpx.Response) -> tuple[str, float | None, bool]:
    """(status name, seconds the API asks us to wait, whether a daily quota is used up)."""
    try:
        error = response.json()["error"]
        status = str(error.get("status", ""))
        delay, daily = None, False
        for detail in error.get("details") or []:
            if str(detail.get("@type", "")).endswith("RetryInfo"):
                delay = float(str(detail.get("retryDelay", "")).rstrip("s"))
            for violation in detail.get("violations") or []:
                daily = daily or "PerDay" in str(violation.get("quotaId", ""))
        return (status if status.replace("_", "").isalpha() else ""), delay, daily
    except (ValueError, KeyError, TypeError, AttributeError):
        return "", None, False


class GeminiProvider:
    name = "gemini"

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        key = settings.gemini_api_key.get_secret_value().strip() if settings.gemini_api_key else ""
        if not key or not settings.llm_model:
            raise LLMUnavailable("GEMINI_API_KEY and LLM_MODEL are required")
        if not (key.isascii() and key.isprintable()):
            raise LLMUnavailable("GEMINI_API_KEY contains invalid characters")
        self.settings, self.model, self.transport, self._key = settings, settings.llm_model, transport, key
        self._last = 0.0
        self._calls = 0

    async def _pace(self) -> float:
        """Stay under a requests-per-minute limit. Effective for one long-lived instance (the evaluation)."""
        rpm = self.settings.llm_requests_per_minute
        wait = max(0.0, self._last + 60 / rpm - time.monotonic()) if rpm and self._last else 0.0
        if wait:
            await asyncio.sleep(wait)
        self._last = time.monotonic()
        return wait

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelReply:
        s = self.settings
        system, turns = contents(messages)
        body: dict[str, Any] = {
            "contents": turns, "generationConfig": {"maxOutputTokens": s.llm_max_tokens},
            "tools": [{"functionDeclarations": [
                {"name": t["name"], "description": t["description"], "parametersJsonSchema": t["parameters"]}
                for t in tools]}]}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        url = f"{s.gemini_base_url.rstrip('/')}/v1beta/models/{self.model}:generateContent"
        retries, waited = 0, 0.0
        while True:
            waited += await self._pace()
            try:
                async with httpx.AsyncClient(timeout=s.llm_timeout, transport=self.transport) as http:
                    response = await http.post(url, json=body, headers={"x-goog-api-key": self._key})
            except httpx.TimeoutException:
                raise LLMTimeout from None
            except httpx.HTTPError:
                raise LLMUnavailable("connection failed") from None
            if response.status_code == 200:
                break
            status, delay, daily = quota_details(response)
            if response.status_code == 429 and daily:
                raise LLMQuotaExhausted("daily quota used up")
            backoff = delay if delay is not None else min(2 ** (retries + 1) * 0.25, 2)
            if (response.status_code in (429, 500, 502, 503, 504) and retries < s.llm_max_retries
                    and backoff <= s.llm_max_retry_wait):
                retries += 1
                waited += backoff
                await asyncio.sleep(backoff)
                continue
            if response.status_code == 429:
                raise LLMRateLimited
            raise LLMUnavailable(f"HTTP {response.status_code} {status}".strip())
        return self._reply(response, retries, int(waited * 1000))

    def _reply(self, response: httpx.Response, retries: int, waited_ms: int) -> ModelReply:
        try:
            data = response.json()
            candidate = (data.get("candidates") or [None])[0]
            if candidate is None:
                raise LLMBadReply("no candidate (prompt blocked)")
            finish = str(candidate.get("finishReason", "STOP"))
            if finish != "STOP":  # truncated, filtered or malformed: never act on part of a reply
                raise LLMBadReply(f"finish reason {finish[:40]}")
            parts = (candidate.get("content") or {}).get("parts") or []
            calls = []
            for part in parts:
                if call := part.get("functionCall"):
                    self._calls += 1
                    calls.append(ToolCall(call.get("id") or f"{LOCAL_ID}{self._calls}", call["name"],
                                          whole_numbers(call.get("args") or {})))
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            usage = data.get("usageMetadata") or {}
            return ModelReply(text, calls, {
                "prompt_tokens": usage.get("promptTokenCount") or 0,
                "completion_tokens": (usage.get("candidatesTokenCount") or 0)
                + (usage.get("thoughtsTokenCount") or 0)}, retries, parts, waited_ms)
        except (ValueError, KeyError, TypeError, AttributeError):
            raise LLMBadReply("unreadable response") from None
