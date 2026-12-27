"""Focused regression tests for per-dish ETA exposure and agent max_eta_minutes enforcement."""
import asyncio
import json
from datetime import UTC, datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.agent import orchestrator as o
from app.agent import prompts
from app.agent.state import ConversationState
from app.core.config import Settings
from app.db.seed import seed
from app.models import User, UserProfile
from app.providers.provider import LLMProvider, ModelReply, ToolCall
from app.services import catalog
from tests.test_database import pytestmark, url  # noqa: F401


class DummyProvider(LLMProvider):
    name = "dummy"
    model = "dummy"

    async def complete(self, messages, tools):
        return ModelReply("ok", [], {}, 0)


CATALOG = {
    "restaurants": [
        {"id": "R931", "name": "FastAndSlow Kitchen", "city": "Bengaluru", "cuisine": "Street Food",
         "rating": 4.5, "is_open": True, "price_band": 1, "latitude": 12.9716, "longitude": 77.5946},
        {"id": "R932", "name": "SlowOnly Kitchen", "city": "Bengaluru", "cuisine": "North Indian",
         "rating": 4.2, "is_open": True, "price_band": 2, "latitude": 12.9716, "longitude": 77.5946},
    ],
    "dishes": [
        {"id": "D9301", "restaurant_id": "R931", "name": "Pani Puri (Regular)", "diet": "veg",
         "jain_friendly": True, "allergens": ["gluten"], "spice_level": 3, "price_paise": 9200,
         "prep_minutes": 21, "available": True},
        {"id": "D9302", "restaurant_id": "R931", "name": "Pani Puri (Combo)", "diet": "veg",
         "jain_friendly": True, "allergens": ["gluten"], "spice_level": 3, "price_paise": 13800,
         "prep_minutes": 39, "available": True},
        {"id": "D9303", "restaurant_id": "R932", "name": "Slow Biryani", "diet": "veg",
         "jain_friendly": False, "allergens": [], "spice_level": 3, "price_paise": 18000,
         "prep_minutes": 45, "available": True},
    ],
}


def _make_turn(state: ConversationState, eta_map: dict[str, int | None], message: str = ""):
    settings = Settings(_env_file=None, jwt_secret="eta-test-secret-0123456789abcdef")
    t = o.Turn(
        token="unused",
        settings=settings,
        provider=DummyProvider(),
        state=state,
        profile={"diet": "veg", "allergens": ["peanuts"], "city": "Bengaluru", "default_budget_paise": 30000},
        message=message,
        now=datetime.now(UTC),
    )
    t.eta_lookup = lambda ref: eta_map.get(ref)
    return t


def test_get_menu_exposes_per_dish_eta_minutes(url):  # noqa: F811
    engine = create_engine(url)
    try:
        with Session(engine) as s, s.begin():
            assert not seed(s, CATALOG, "official")["failures"]
            user = User(is_eval=True)
            user.profile = UserProfile(
                city="Bengaluru", diet="veg", allergens=["peanuts"],
                address_line="City Centre", latitude=12.9716, longitude=77.5946,
                default_budget_paise=30000,
            )
            s.add(user)
            s.flush()
            settings = Settings(_env_file=None, database_url=url, jwt_secret="eta-test-secret-0123456789abcdef")
            menu = catalog.menu(s, user, settings, "R931")
            by_id = {d["id"]: d for d in menu["dishes"]}
            assert by_id["D9301"]["eta_minutes"] == 21
            assert by_id["D9302"]["eta_minutes"] == 39

            # prompts.compact keeps eta_minutes for the model while dropping prep_minutes.
            wrapped = json.loads(prompts.wrap_tool_result("get_menu", menu))["result"]["dishes"]
            wrapped_by_id = {d["id"]: d for d in wrapped}
            assert wrapped_by_id["D9301"]["eta_minutes"] == 21
            assert wrapped_by_id["D9302"]["eta_minutes"] == 39
            assert "prep_minutes" not in wrapped_by_id["D9301"]

            # Multiple dishes with different ETAs: screen_eta marks only slower dish ineligible.
            state = ConversationState(soft={"max_eta_minutes": 30})
            t = _make_turn(state, {"D9301": 21, "D9302": 39})
            screened = o.screen_eta(t, "get_menu", menu)
            s_by_id = {d["id"]: d for d in screened["dishes"]}
            assert s_by_id["D9301"]["eligible"] is True
            assert s_by_id["D9302"]["eligible"] is False
            assert s_by_id["D9302"]["block_reason"] == "ETA_EXCEEDED"
    finally:
        engine.dispose()


def test_qualifying_dish_allowed_and_slower_dish_rejected(monkeypatch):
    called = []

    async def fake_tool(t, name, args):
        called.append((name, args))
        if name == "add_to_cart":
            return False, {
                "version": 1, "restaurant_id": "R931",
                "items": [{"dish_id": args["dish_id"], "name": "Pani Puri (Regular)", "quantity": 1,
                           "unit_price_paise": 9200}],
                "subtotal_paise": 9200, "delivery_fee_paise": 3000, "packaging_fee_paise": 1000,
                "tax_paise": 460, "total_paise": 13660,
            }
        return False, {"items": [], "version": None}

    monkeypatch.setattr(o, "tool", fake_tool)
    state = ConversationState(soft={"max_eta_minutes": 30})
    t = _make_turn(state, {"D9301": 21, "D9302": 39}, message="spicy under 300 in 30 minutes")

    # Slower dish (39 min > 30 min) is deterministically rejected without hitting add_to_cart.
    slow_res = json.loads(asyncio.run(o.run_call(t, ToolCall("c1", "add_to_cart", {"dish_id": "D9302"}))))
    assert slow_res["result"]["error"]["code"] == "REJECTED_BY_POLICY"
    assert called == []
    assert t.eta_refused is True
    assert "39 min" in t.add_failures[0]

    # When nothing was added, compose asks whether the user wants an alternative.
    reply = asyncio.run(o.compose(t, "Sorry"))
    assert "alternative" in reply.lower()
    assert "39 min" in reply

    # Qualifying dish (21 min <= 30 min) succeeds.
    t_ok = _make_turn(ConversationState(soft={"max_eta_minutes": 30}), {"D9301": 21, "D9302": 39})
    ok_res = json.loads(asyncio.run(o.run_call(t_ok, ToolCall("c2", "add_to_cart", {"dish_id": "D9301"}))))
    assert "error" not in ok_res["result"]
    assert called == [("add_to_cart", {"dish_id": "D9301", "quantity": 1, "replace_cart": False})]


def test_no_qualifying_dish_available_blocks_preview_and_asks_alternative(monkeypatch):
    async def fake_tool(t, name, args):
        if name == "view_cart":
            return False, {"items": [{"dish_id": "D9303", "name": "Slow Biryani", "quantity": 1}], "version": 1}
        raise AssertionError(f"unexpected tool call {name}")

    monkeypatch.setattr(o, "tool", fake_tool)
    state = ConversationState(soft={"max_eta_minutes": 30})
    t = _make_turn(state, {"D9303": 45})

    # All menu items screened ineligible.
    menu = {"dishes": [{"id": "D9303", "name": "Slow Biryani", "eligible": True, "eta_minutes": 45}]}
    screened = o.screen_eta(t, "get_menu", menu)
    assert screened["dishes"][0]["eligible"] is False
    assert screened["dishes"][0]["block_reason"] == "ETA_EXCEEDED"

    # Cart containing slow dish cannot reach preview_order.
    res = json.loads(asyncio.run(o.run_call(t, ToolCall("c1", "preview_order", {}))))
    assert res["result"]["error"]["code"] == "REJECTED_BY_POLICY"
    assert "45 min" in res["result"]["error"]["message"]


def test_eta_constraint_survives_multiple_tool_calls_and_turns(monkeypatch):
    seen_search_args = []

    async def fake_tool(t, name, args):
        if name == "search_restaurants":
            seen_search_args.append(args)
            return False, {"total": 0, "items": []}
        raise AssertionError(f"unexpected tool call {name}")

    monkeypatch.setattr(o, "tool", fake_tool)

    # Original ETA constraint persists in ConversationState across calls and follow-up turns.
    state = ConversationState(soft={"max_eta_minutes": 30})
    t_followup = _make_turn(state, {"D9302": 39, "D9303": 45}, message="you choose one")

    # search_restaurants without max_eta_minutes automatically receives persisted 30-min cap.
    asyncio.run(o.run_call(t_followup, ToolCall("c1", "search_restaurants", {"query": "pani puri"})))
    assert seen_search_args == [
        {"vegetarian_only": False, "sort": "rating", "query": "pani puri", "limit": 5, "max_eta_minutes": 30},
    ]

    # A slow dish attempted on the follow-up turn is still rejected.
    blocked = json.loads(asyncio.run(o.run_call(t_followup, ToolCall("c2", "add_to_cart", {"dish_id": "D9302"}))))
    assert blocked["result"]["error"]["code"] == "REJECTED_BY_POLICY"

    # A dish with unverifiable (None) ETA is also blocked when the user stated a cap.
    t_unknown = _make_turn(ConversationState(soft={"max_eta_minutes": 30}), {"D9302": None})
    unknown = json.loads(asyncio.run(o.run_call(t_unknown, ToolCall("c3", "add_to_cart", {"dish_id": "D9302"}))))
    assert unknown["result"]["error"]["code"] == "REJECTED_BY_POLICY"
    assert "can't be verified" in unknown["result"]["error"]["message"]
