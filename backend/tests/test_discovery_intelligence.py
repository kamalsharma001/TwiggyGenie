"""Regression tests for Genie discovery intent, availability reasoning, and MCP call efficiency."""
import asyncio
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import SecretStr

from app.agent import orchestrator as o
from app.agent.state import ConversationState
from app.core.config import Settings
from app.providers.provider import DemoProvider, _extract_cuisine, _extract_query
from app.services.catalog import mentions


def _turn(message: str, *, state: ConversationState | None = None,
          profile: dict[str, Any] | None = None,
          eta_lookup: Any = None) -> o.Turn:
    settings = Settings(_env_file=None, jwt_secret=SecretStr("discovery-test-secret-0123456789abcd"))  # type: ignore[call-arg]
    t = o.Turn(
        token="unused",
        settings=settings,
        provider=DemoProvider(),
        state=state or ConversationState(),
        profile=profile or {"diet": "veg", "allergens": [], "city": "Bengaluru", "default_budget_paise": 100000},
        message=message,
        now=datetime.now(UTC),
    )
    if eta_lookup is not None:
        t.eta_lookup = eta_lookup
    return t


def test_query_and_cuisine_extraction_for_natural_phrasing() -> None:
    assert _extract_query("do we have gulab jamun") == "gulab jamun"
    assert _extract_query("Is Paneer Butter Masala available?") == "paneer butter masala"
    assert _extract_query("got any masala dosa today?") == "masala dosa"
    assert _extract_query("spicy vegetarian food under ₹300") == ""
    assert _extract_cuisine("show me South Indian food") == "South Indian"
    assert _extract_query("show me South Indian food") == ""
    assert _extract_query("add gulab jamun special") == "gulab jamun special"


def test_catalog_mentions_handles_plurals_and_compact_names() -> None:
    assert mentions("gulab", "gulab jamun")
    assert mentions("gulabjamun", "gulab jamun")
    assert mentions("brownies", "chocolate brownie")
    assert mentions("biryanis", "veg biryani")
    assert mentions("dishes", "special dish")


def test_do_we_have_gulab_jamun_reports_available_and_skips_redundant_view_cart(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_call_tool(_url: str, _token: str, name: str, args: dict[str, Any], _timeout: float):
        calls.append((name, args))
        if name == "search_restaurants":
            return False, {
                "total": 2,
                "items": [
                    {
                        "id": "R031", "name": "Biryani Express 31", "cuisine": "Desserts",
                        "rating": "4.7", "from_price_paise": 12400, "eta_minutes": 28,
                        "matching_dishes": [
                            {"id": "D1371", "name": "Gulab Jamun", "price_paise": 18700,
                             "diet": "veg", "spice_level": None, "restaurant_id": "R031",
                             "restaurant_name": "Biryani Express 31", "eta_minutes": 28},
                            {"id": "D1374", "name": "Gulab Jamun (Regular)", "price_paise": 15600,
                             "diet": "veg", "spice_level": None, "restaurant_id": "R031",
                             "restaurant_name": "Biryani Express 31", "eta_minutes": 28},
                            {"id": "D1375", "name": "Gulab Jamun (Special)", "price_paise": 12400,
                             "diet": "veg", "spice_level": None, "restaurant_id": "R031",
                             "restaurant_name": "Biryani Express 31", "eta_minutes": 28},
                        ],
                    },
                    {
                        "id": "R055", "name": "Desi Cafe 55", "cuisine": "Desserts",
                        "rating": "4.5", "from_price_paise": 10000, "eta_minutes": 25,
                        "matching_dishes": [
                            {"id": "D1901", "name": "Gulab Jamun (Combo)", "price_paise": 10000,
                             "diet": "veg", "spice_level": None, "restaurant_id": "R055",
                             "restaurant_name": "Desi Cafe 55", "eta_minutes": 25},
                        ],
                    },
                ],
            }
        raise AssertionError(f"Unexpected tool call on IDLE discovery turn: {name}")

    monkeypatch.setattr(o, "call_tool", fake_call_tool)
    state = ConversationState()
    state.soft["selected_city"] = "Bengaluru"
    t = _turn("do we have gulab jamun", state=state)
    reply = asyncio.run(o.run_turn(t, [], None))

    assert calls == [
        ("search_restaurants", {"city": "Bengaluru", "vegetarian_only": False,
                                "sort": "rating", "query": "gulab jamun", "limit": 8})
    ]
    assert reply.startswith("Yes! Gulab Jamun is available.")
    assert "Biryani Express 31" in reply
    assert "Desi Cafe 55" in reply
    assert len(t.cards["dishes"]) == 4


def test_genuinely_unavailable_dish_falls_back_honestly(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_call_tool(_url: str, _token: str, name: str, args: dict[str, Any], _timeout: float):
        calls.append((name, args))
        if args.get("query") == "unicorn pizza":
            return False, {"total": 0, "items": []}
        return False, {
            "total": 1,
            "items": [{
                "id": "R001", "name": "Udupi Kitchen", "cuisine": "South Indian",
                "rating": "4.6", "from_price_paise": 14000, "eta_minutes": 24,
            }],
        }

    monkeypatch.setattr(o, "call_tool", fake_call_tool)
    t = _turn("do we have unicorn pizza")
    reply = asyncio.run(o.run_turn(t, [], None))

    assert len(calls) == 2
    assert "isn't available" in reply.lower()
    assert "Udupi Kitchen" in reply
    assert "dishes" not in t.cards


def test_search_tool_failure_does_not_claim_dish_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_call_tool(_url: str, _token: str, _name: str, _args: dict[str, Any], _timeout: float):
        return True, {"error": {"code": "SERVICE_UNAVAILABLE"}}

    monkeypatch.setattr(o, "call_tool", fake_call_tool)
    t = _turn("do we have gulab jamun")
    reply = asyncio.run(o.run_turn(t, [], None))

    assert "couldn't check the catalogue" in reply.lower()
    assert "isn't available" not in reply.lower()


def test_allergen_and_followup_variant_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    add_calls: list[dict[str, Any]] = []

    async def fake_call_tool(_url: str, _token: str, name: str, args: dict[str, Any], _timeout: float):
        if name == "view_cart":
            return False, {"version": 1, "restaurant_id": None, "items": [], "subtotal_paise": 0,
                           "delivery_fee_paise": 0, "packaging_fee_paise": 0, "tax_paise": 0, "total_paise": 0}
        if name == "add_to_cart":
            add_calls.append(args)
            return False, {
                "version": 2, "restaurant_id": "R031",
                "items": [{"dish_id": args["dish_id"], "name": "Gulab Jamun (Special)",
                           "quantity": args["quantity"], "unit_price_paise": 12400}],
                "subtotal_paise": 24800, "delivery_fee_paise": 3000, "packaging_fee_paise": 1000,
                "tax_paise": 1240, "total_paise": 30040,
            }
        raise AssertionError(f"Unexpected call: {name}")

    monkeypatch.setattr(o, "call_tool", fake_call_tool)
    state = ConversationState(
        shown_dishes=[
            {"position": 1, "id": "D1371", "name": "Gulab Jamun", "price_paise": 18700, "restaurant": "Biryani Express 31"},
            {"position": 2, "id": "D1375", "name": "Gulab Jamun (Special)", "price_paise": 12400, "restaurant": "Biryani Express 31"},
            {"position": 3, "id": "D9999", "name": "Peanut Barfi", "price_paise": 11000, "restaurant": "Biryani Express 31"},
        ],
    )
    t = _turn("add two gulab jamun special", state=state)
    t.lookup = lambda ref: ("Peanut Barfi", ["peanuts"]) if ref == "D9999" else ("Gulab Jamun (Special)", [])
    reply = asyncio.run(o.run_turn(t, [], None))

    assert "added" in reply.lower()
    assert add_calls == [{"dish_id": "D1375", "quantity": 2}]
    assert t.cards["cart"]["items"][0]["name"] == "Gulab Jamun (Special)"
    assert t.cards["cart"]["items"][0]["quantity"] == 2

    # Allergen restriction blocks unsafe add before reaching MCP add_to_cart.
    blocked_state = ConversationState(shown_dishes=list(state.shown_dishes))
    blocked_state.hard["allergies"] = ["peanuts"]
    t_bad = _turn("add peanut barfi", state=blocked_state)
    t_bad.lookup = t.lookup
    bad_reply = asyncio.run(o.run_turn(t_bad, [], None))
    assert "peanuts" in bad_reply.lower()
    assert len(add_calls) == 1
