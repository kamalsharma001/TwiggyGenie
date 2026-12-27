"""Additive REST routes for Smart Meal Composer.

Reuses existing auth, rate limiting, commerce pricing/validation, and IdempotencyKey.
Does not alter any existing /api/genie/chat, /api/cart, /api/orders, or /mcp contract."""
import asyncio
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from app.agent.exceptions import AgentError
from app.api.deps import Config, Current, Db
from app.api.limit import limit
from app.core.config import Settings
from app.providers.provider import get_provider
from app.services import meal_composer as mc

router = APIRouter(prefix="/api/genie/meals")


class ComposeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: Annotated[str, Field(max_length=1000)] = ""
    people: Annotated[StrictInt, Field(ge=1, le=mc.MAX_PEOPLE)] | None = None
    meal_type: Literal["breakfast", "lunch", "dinner", "snacks"] | None = None
    diet: Literal["veg", "vegan", "jain", "eggetarian", "nonveg"] | None = None
    allergens: list[Annotated[str, Field(max_length=50)]] | None = Field(default=None, max_length=20)
    cuisine: Annotated[str, Field(max_length=60)] | None = None
    budget: Annotated[StrictInt, Field(gt=0, le=1_000_000)] | None = None
    extra_exclusions: list[Annotated[str, Field(max_length=50)]] | None = Field(default=None, max_length=20)
    current_proposal: dict[str, Any] | None = None


class MealItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dish_id: Annotated[str, Field(max_length=36)]
    quantity: Annotated[StrictInt, Field(ge=1, le=20)]


class AddMealRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: uuid.UUID
    items: Annotated[list[MealItem], Field(min_length=1, max_length=20)]
    replace_cart: StrictBool = True
    max_total_paise: Annotated[StrictInt, Field(gt=0, le=100_000_000)] | None = None


async def _polish_explanation(settings: Settings, fallback: str, proposal: dict[str, Any]) -> str:
    """Optionally ask the configured real LLM to write a friendly summary of the already-validated meal.

    The LLM receives NO tools, NO catalogue descriptions, and CANNOT change dishes, prices, or rules.
    Falls back seamlessly to the deterministic backend summary on demo mode or provider errors."""
    if settings.llm_provider == "demo":
        return fallback
    try:
        provider = get_provider(settings)
        items_summary = ", ".join(
            f"{i['quantity']}x {i['name']} (₹{i['unit_price_paise'] / 100:.0f})"
            for i in proposal["items"]
        )
        messages = [
            {
                "role": "system",
                "content": (
                    "You are Twiggy Genie. In 2 concise sentences, explain why this backend-validated meal "
                    "fits the user. Do NOT invent dishes, prices, serving sizes, or ratings, and do NOT "
                    "claim any order was placed."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Restaurant: {proposal['restaurant_name']} ({proposal['cuisine']}). "
                    f"Items: {items_summary}. Total: ₹{proposal['pricing']['total_paise'] / 100:.2f}. "
                    f"Group size: {proposal['people']} (serving sizes unverified). Verified summary: {fallback}"
                ),
            },
        ]
        reply = await provider.complete(messages, [])
        text = reply.text.strip()
        return text if text and len(text) <= 700 else fallback
    except (AgentError, ValueError, RuntimeError):
        return fallback


@router.post("/compose", dependencies=[Depends(limit("chat"))])
def compose(body: ComposeRequest, principal: Current, session: Db, settings: Config) -> dict[str, Any]:
    result = mc.compose_meal(
        session,
        principal.user,
        settings,
        body.message,
        people=body.people,
        meal_type=body.meal_type,
        diet=body.diet,
        allergens=body.allergens,
        cuisine=body.cuisine,
        budget_rupees=body.budget,
        current_proposal=body.current_proposal,
        extra_exclusions=body.extra_exclusions,
    )
    if result["status"] == "PROPOSED" and result["proposal"] is not None:
        result["explanation"] = asyncio.run(
            _polish_explanation(settings, result["explanation"], result["proposal"])
        )
    return result


@router.post("/add-to-cart")
def add_to_cart(body: AddMealRequest, principal: Current, session: Db, settings: Config) -> dict[str, Any]:
    result = mc.add_meal_to_cart(
        session,
        principal.user,
        settings,
        datetime.now(UTC),
        body.request_id,
        [i.model_dump() for i in body.items],
        replace_cart=body.replace_cart,
        max_total_paise=body.max_total_paise,
    )
    session.commit()
    return result
