"""Scripted stand-in for a language model: replies come from a list, so tests are deterministic."""
import json
from typing import Any

from app.providers.provider import ModelReply, ToolCall


class ScriptedProvider:
    name, model = "scripted", "test"

    def __init__(self, *replies: Any):
        self.replies, self.requests = list(replies), []

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelReply:
        self.requests.append(json.loads(json.dumps(messages)))
        if not self.replies:
            return ModelReply("(script finished)")
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item(messages) if callable(item) else item

def say(text: str) -> ModelReply:
    return ModelReply(text)

def call(name: str, **arguments: Any) -> ModelReply:
    return ModelReply(tool_calls=[ToolCall(f"c-{name}", name, arguments)])

def calls(*pairs: tuple[str, dict[str, Any]]) -> ModelReply:
    return ModelReply(tool_calls=[ToolCall(f"c{i}", n, a) for i, (n, a) in enumerate(pairs)])
