"""Additive REST endpoints for Genie Food Mood discovery.

Reuses existing auth, rate limiting, catalogue filtering, and LLM provider
abstraction. Does not alter any existing REST or MCP contract."""
import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from app.agent.exceptions import AgentError
from app.api.deps import Config, Current, Db
from app.api.limit import limit
from app.core.config import Settings
from app.providers.provider import get_provider
from app.services import food_mood as fm

router = APIRouter()
MoodId = Annotated[str, Path(max_length=32)]


class MoodQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mood: Annotated[str, Field(max_length=32)]
    message: Annotated[str, Field(max_length=500)] = ""
    city: Annotated[str, Field(max_length=60)] | None = None
    cuisine: Annotated[str, Field(max_length=60)] | None = None
    vegetarian_only: StrictBool = False
    max_price_paise: Annotated[StrictInt, Field(gt=0, le=100_000_000)] | None = None
    max_spice: Annotated[StrictInt, Field(ge=0, le=5)] | None = None
    limit: Annotated[StrictInt, Field(ge=1, le=30)] = 12


async def _polish_mood_summary(settings: Settings, fallback: str, result: dict[str, Any]) -> str:
    if settings.llm_provider == "demo" or not result["items"]:
        return fallback
    try:
        provider = get_provider(settings)
        sample = ", ".join(
            f"{i['name']} (₹{i['price_paise'] / 100:.0f}, spice {i['spice_level']}/5)"
            for i in result["items"][:4]
        )
        messages = [
            {
                "role": "system",
                "content": (
                    "You are Twiggy Genie. In 1-2 short sentences, introduce these verified food-mood "
                    "recommendations. Do NOT invent dishes, prices, ratings, or nutritional claims."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Mood: {result['mood']['label']}. City: {result['city']}. "
                    f"Verified picks: {sample}. Fallback summary: {fallback}"
                ),
            },
        ]
        reply = await provider.complete(messages, [])
        text = reply.text.strip()
        return text if text and len(text) <= 450 else fallback
    except (AgentError, ValueError, RuntimeError):
        return fallback


@router.get("/api/moods")
def moods() -> dict[str, Any]:
    return {"moods": fm.list_moods()}


@router.get("/api/public/moods/{mood_id}/dishes")
def public_mood_dishes(
    mood_id: MoodId,
    session: Db,
    settings: Config,
    city: str | None = None,
    cuisine: str | None = None,
    vegetarian_only: bool = False,
    max_price_paise: Annotated[int | None, Query(gt=0)] = None,
    max_spice: Annotated[int | None, Query(ge=0, le=5)] = None,
    limit_count: Annotated[int, Query(alias="limit", ge=1, le=30)] = 12,
) -> dict[str, Any]:
    return fm.find_mood_dishes(
        session,
        settings,
        mood_id,
        user=None,
        city=city,
        cuisine=cuisine,
        vegetarian_only=vegetarian_only,
        max_price_paise=max_price_paise,
        max_spice=max_spice,
        limit=limit_count,
    )


@router.post("/api/genie/mood", dependencies=[Depends(limit("chat"))])
def genie_mood(body: MoodQuery, principal: Current, session: Db, settings: Config) -> dict[str, Any]:
    result = fm.find_mood_dishes(
        session,
        settings,
        body.mood,
        user=principal.user,
        city=body.city,
        message=body.message,
        cuisine=body.cuisine,
        vegetarian_only=body.vegetarian_only,
        max_price_paise=body.max_price_paise,
        max_spice=body.max_spice,
        limit=body.limit,
    )
    result["summary"] = asyncio.run(_polish_mood_summary(settings, result["summary"], result))
    return result
