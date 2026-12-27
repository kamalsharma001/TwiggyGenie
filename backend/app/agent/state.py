"""Authoritative conversation state. Stored in conversations.state; the model never writes it.
confirmation_id and approval_id live here only: they are never shown to the model or the client."""
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

Phase = Literal["IDLE", "CART_READY", "AWAITING_CONFIRMATION", "AWAITING_SECOND_CONFIRMATION", "PLACED"]

class Pending(BaseModel):
    confirmation_id: str
    expires_at: datetime
    cart_version: int
    total_paise: int
    high_value: bool
    preview: dict[str, Any]
    approval_id: str | None = None

class ConversationState(BaseModel):
    phase: Phase = "IDLE"
    hard: dict[str, Any] = Field(default_factory=dict)
    soft: dict[str, Any] = Field(default_factory=dict)
    restaurant_id: str | None = None
    cart_version: int | None = None
    cart_items: int = 0
    pending: Pending | None = None
    last_order_id: str | None = None
    known_orders: list[str] = Field(default_factory=list)
    last_tools: list[dict[str, Any]] = Field(default_factory=list)

    shown_restaurants: list[dict[str, Any]] = Field(default_factory=list)  # for "the second one"
    shown_dishes: list[dict[str, Any]] = Field(default_factory=list)
    last_query: str | None = None
    last_city: str | None = None
    last_context_at: datetime | None = None
    last_restaurant_id: str | None = None
    selected_dish_id: str | None = None
    pending_action: str | None = None

    def invalidate_pending(self) -> None:
        self.pending = None
        self.phase = "CART_READY" if self.cart_items else "IDLE"

    def context_fresh(self, now: datetime, ttl_seconds: int = 900) -> bool:
        """True if stored discovery context is within TTL (legacy states without timestamp stay valid)."""
        if not (self.shown_dishes or self.shown_restaurants):
            return False
        if self.last_context_at is None:
            return True
        return (now - self.last_context_at).total_seconds() <= ttl_seconds

    def note_tool(self, name: str, ok: bool, ms: int) -> None:
        self.last_tools = [*self.last_tools, {"tool": name, "ok": ok, "ms": ms}][-8:]
