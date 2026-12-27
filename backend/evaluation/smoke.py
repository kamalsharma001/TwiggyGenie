"""A few REAL API calls that check tool calling, structured arguments, returning a result and a follow-up.

    cd backend && python -m evaluation.smoke

Uses LLM_PROVIDER and its key from the environment or .env. No database, no orders. Prints no secrets."""
import asyncio
import json
import sys
from typing import Any

from app.agent import prompts, tool_registry
from app.agent.exceptions import AgentError
from app.core.config import Settings
from app.providers.provider import LLMProvider, ModelReply, get_provider

DISH = {"id": "D0001", "name": "Masala Dosa", "price_paise": 12000}
RESULT = {"total": 1, "items": [{"id": "R001", "name": "Test Kitchen", "matching_dishes": [DISH]}]}


def turn(reply: ModelReply, results: dict[str, Any]) -> list[dict[str, Any]]:
    """The assistant message and tool results exactly as the orchestrator builds them."""
    assistant = {"role": "assistant", "content": reply.text or None, **({"_raw": reply.raw} if reply.raw else {}),
                 "tool_calls": [{"id": c.id, "type": "function", "function": {
                     "name": c.name, "arguments": json.dumps(c.arguments)}} for c in reply.tool_calls]}
    return [assistant, *({"role": "tool", "tool_call_id": c.id,
                          "content": prompts.wrap_tool_result(c.name, results)} for c in reply.tool_calls)]


def check(label: str, ok: bool, detail: Any = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {label}  {detail}")
    if not ok:
        raise SystemExit(1)


async def smoke(provider: LLMProvider) -> None:
    specs = tool_registry.specs()
    messages: list[dict[str, Any]] = [{"role": "system", "content": prompts.SYSTEM_PROMPT},
                                      {"role": "user", "content": "Show me masala dosa options."}]
    first = await provider.complete(messages, specs)
    call = first.tool_calls[0] if first.tool_calls else None
    check("tool call", call is not None and call.name == "search_restaurants", call and call.name)
    assert call is not None
    args = tool_registry.validate(call.name, call.arguments)
    check("structured arguments", "dosa" in str(args.get("query", "")).lower(), args)
    messages += turn(first, RESULT)
    second = await provider.complete(messages, specs)
    check("tool result accepted", bool(second.text or second.tool_calls), second.text[:80])
    for _ in range(3):
        if not second.tool_calls:
            break
        messages += turn(second, RESULT)
        second = await provider.complete(messages, specs)
    messages += [{"role": "assistant", "content": second.text or "Here is one option."},
                 {"role": "user", "content": "Add two of that to my cart."}]
    third = await provider.complete(messages, specs)
    if third.tool_calls and all(c.name != "add_to_cart" for c in third.tool_calls):  # one extra lookup is fine
        messages += turn(third, RESULT)
        third = await provider.complete(messages, specs)
    added = next((c for c in third.tool_calls if c.name == "add_to_cart"), None)
    check("follow-up uses context", added is not None and added.arguments.get("dish_id") == DISH["id"]
          and added.arguments.get("quantity") == 2, added and added.arguments)


def main() -> None:
    settings = Settings()
    if settings.llm_provider == "demo":
        raise SystemExit("Set LLM_PROVIDER to a real provider first.")
    try:
        provider = get_provider(settings)
        asyncio.run(smoke(provider))
    except AgentError as exc:
        print(f"FAIL  provider error: {exc.category} {exc}")
        sys.exit(1)
    print(f"All checks passed against real provider {provider.name}, model {provider.model}.")


if __name__ == "__main__":
    main()
