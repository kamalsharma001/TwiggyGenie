"""Regression tests for deterministic query processing, context reuse/expiry, and selective LLM usage."""
import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import SecretStr

from app.agent import orchestrator as o
from app.agent import query_processor as qp
from app.agent.state import ConversationState
from app.core.config import Settings
from app.providers.provider import ModelReply


class CountingProvider:
    name = "counting"
    model = "test"

    def __init__(self, reply: str = "LLM handled.") -> None:
        self.calls = 0
        self._reply = reply

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelReply:
        self.calls += 1
        return ModelReply(self._reply)


def _turn(message: str, *, provider: Any = None, state: ConversationState | None = None,
          now: datetime | None = None) -> o.Turn:
    settings = Settings(_env_file=None, jwt_secret=SecretStr("qp-test-secret-0123456789abcdefgh"))  # type: ignore[call-arg]
    return o.Turn(
        token="unused",
        settings=settings,
        provider=provider or CountingProvider(),
        state=state or ConversationState(),
        profile={"diet": "veg", "allergens": [], "city": "Bengaluru", "default_budget_paise": 100000},
        message=message,
        now=now or datetime.now(UTC),
    )


def test_deterministic_intent_classification_and_ambiguous_fallback() -> None:
    p1 = qp.analyze("do we have gulab jamun")
    assert p1.intent == "dish_search" and p1.confidence == "high" and p1.dish_query == "gulab jamun"
    assert p1.availability_question is True

    p2 = qp.analyze("show me South Indian food")
    assert p2.intent == "cuisine_search" and p2.confidence == "high" and p2.cuisine == "South Indian"

    p3 = qp.analyze("spicy vegetarian food under ₹300")
    assert p3.intent == "restaurant_search" and p3.vegetarian_only is True and p3.max_price_paise == 30000

    p4 = qp.analyze("find the cheapest one", has_shown_dishes=True)
    assert p4.intent == "select_cheapest" and p4.confidence == "high"

    p5 = qp.analyze("only under ₹150", has_shown_dishes=True)
    assert p5.intent == "filter_shown" and p5.max_price_paise == 15000

    p6 = qp.analyze("compare two North Indian dishes")
    assert p6.intent == "ambiguous" and p6.confidence == "low"

    p7 = qp.analyze("plan a dinner for 3 people without peanuts")
    assert p7.intent == "ambiguous" and p7.confidence == "low"


def test_deterministic_search_skips_external_llm() -> None:
    calls: list[str] = []

    def executor(name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        calls.append(name)
        return False, {
            "total": 1,
            "items": [{
                "id": "R031", "name": "Biryani Express 31", "cuisine": "Desserts",
                "rating": "4.7", "from_price_paise": 12400, "eta_minutes": 28,
                "matching_dishes": [
                    {"id": "D1371", "name": "Gulab Jamun", "price_paise": 18700, "diet": "veg",
                     "spice_level": None, "restaurant_id": "R031", "restaurant_name": "Biryani Express 31",
                     "eta_minutes": 28},
                ],
            }],
        }

    provider = CountingProvider()
    t = _turn("do we have gulab jamun", provider=provider)
    t.executor = executor
    reply = asyncio.run(o.run_turn(t, [], None))

    assert provider.calls == 0
    assert t.llm_calls == 0
    assert t.deterministic is True
    assert calls == ["search_restaurants"]
    assert reply.startswith("Yes! Gulab Jamun is available.")
    assert t.state.last_context_at is not None
    assert len(t.state.shown_dishes) == 1


def test_context_reuse_makes_zero_llm_and_zero_tool_calls() -> None:
    now = datetime.now(UTC)
    state = ConversationState(
        shown_dishes=[
            {"position": 1, "id": "D1", "name": "Dish A", "price_paise": 25000, "restaurant": "Place 1"},
            {"position": 2, "id": "D2", "name": "Dish B", "price_paise": 12000, "restaurant": "Place 2"},
        ],
        last_context_at=now,
    )
    called = False

    def fail_exec(name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        nonlocal called
        called = True
        raise AssertionError(f"Should not execute tool {name}")

    provider = CountingProvider()
    t1 = _turn("find the cheapest one", provider=provider, state=state, now=now)
    t1.executor = fail_exec
    r1 = asyncio.run(o.run_turn(t1, [], None))
    assert "Dish B" in r1 and "₹120" in r1
    assert provider.calls == 0 and not called and state.selected_dish_id == "D2"

    t2 = _turn("only under ₹150", provider=provider, state=state, now=now)
    t2.executor = fail_exec
    r2 = asyncio.run(o.run_turn(t2, [], None))
    assert "Dish B" in r2 and "Dish A" not in r2
    assert provider.calls == 0 and not called


def test_expired_context_is_not_reused() -> None:
    now = datetime.now(UTC)
    stale_state = ConversationState(
        shown_dishes=[{"position": 1, "id": "D1", "name": "Old Dish", "price_paise": 10000, "restaurant": "Old"}],
        last_context_at=now - timedelta(minutes=20),
    )
    assert stale_state.context_fresh(now, ttl_seconds=900) is False

    provider = CountingProvider("Fallback LLM reply.")
    t = _turn("find the cheapest one", provider=provider, state=stale_state, now=now)
    t.executor = lambda name, args: (False, {"total": 0, "items": []})
    asyncio.run(o.run_turn(t, [], None))
    # Expired context means cheapest must NOT pick Old Dish from stale state.
    assert stale_state.selected_dish_id is None


def test_ambiguous_request_routes_to_llm() -> None:
    provider = CountingProvider("Here is a balanced comparison.")
    t = _turn("compare two dishes for dinner", provider=provider)
    reply = asyncio.run(o.run_turn(t, [], None))

    assert provider.calls == 1
    assert t.llm_calls == 1
    assert t.deterministic is False
    assert reply == "Here is a balanced comparison."


def test_deterministic_preview_never_places_order(monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[str] = []
    now = datetime.now(UTC)

    def executor(name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        called.append(name)
        if name == "view_cart":
            return False, {"version": 2, "restaurant_id": "R031", "items": [{"dish_id": "D1", "name": "Dish", "quantity": 1, "unit_price_paise": 15000}],
                           "subtotal_paise": 15000, "delivery_fee_paise": 3000, "packaging_fee_paise": 1000, "tax_paise": 750, "total_paise": 19750}
        if name == "preview_order":
            return False, {
                "confirmation_id": "conf-123", "expires_at": (now + timedelta(minutes=5)).isoformat(),
                "cart_version": 2, "total_paise": 19750, "requires_high_value_approval": False,
                "restaurant": "Biryani Express 31", "address": "1 Main Rd", "city": "Bengaluru",
                "items": [{"name": "Dish", "quantity": 1, "unit_price_paise": 15000}],
                "subtotal_paise": 15000, "delivery_fee_paise": 3000, "packaging_fee_paise": 1000,
                "tax_paise": 750, "eta_minutes": 25,
            }
        raise AssertionError(f"Unexpected tool: {name}")

    provider = CountingProvider()
    t = _turn("preview order", provider=provider, now=now)
    t.executor = executor
    reply = asyncio.run(o.run_turn(t, [], None))

    assert provider.calls == 0
    assert "place_order" not in called
    assert "preview_order" in called
    assert t.state.phase == "AWAITING_CONFIRMATION"
    assert "Total payable" in reply
