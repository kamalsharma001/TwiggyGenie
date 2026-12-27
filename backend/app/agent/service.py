"""Entry point used by REST: persistence, locking, logging. Sync, with a private event loop per turn."""
import asyncio
import json
import logging
import re
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.agent import cart_commands, policy, prompts
from app.agent import orchestrator as o
from app.agent.exceptions import AgentError
from app.agent.state import ConversationState
from app.core.config import Settings
from app.models import Conversation, Dish, Message, User
from app.providers.provider import LLMProvider
from app.services import catalog
from app.services import commerce as c
from app.services.commerce import CommerceError, profile_of
from app.services.idempotency import add_once
from app.services.ids import resolve

log = logging.getLogger("twiggy.agent")
SAFE_TOOLS = frozenset({
    "search_restaurants", "get_menu", "add_to_cart", "view_cart",
    "preview_order", "place_order", "track_order", "cancel_order",
})
SAFE_ERROR_CODE = re.compile(r"^[A-Z][A-Z0-9_]{0,48}$")


def _safe_error_code(value: Any) -> str:
    if isinstance(value, str) and SAFE_ERROR_CODE.match(value):
        return value
    return "ERROR"


def sanitize_tool_trace(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return UI-safe MCP tool trace entries (allowlisted fields only, zero secrets/payloads)."""
    trace: list[dict[str, Any]] = []
    for entry in entries:
        raw_tool = entry.get("tool")
        safe_tool = raw_tool if isinstance(raw_tool, str) and raw_tool in SAFE_TOOLS else (
            "unknown_tool" if raw_tool is not None else None
        )
        raw_ms = entry.get("ms")
        safe_ms = raw_ms if type(raw_ms) is int and raw_ms >= 0 else None
        if "rejected" in entry:
            trace.append({
                "tool": safe_tool, "ok": False, "status": "rejected",
                "ms": safe_ms, "error_code": _safe_error_code(entry.get("rejected")),
            })
        elif safe_tool is None and "error" in entry:
            trace.append({
                "tool": None, "ok": False, "status": "stopped",
                "ms": safe_ms, "error_code": _safe_error_code(entry.get("error")),
            })
        else:
            ok = entry.get("ok") is True
            trace.append({
                "tool": safe_tool, "ok": ok, "status": "ok" if ok else "failed",
                "ms": safe_ms, "error_code": None if ok else _safe_error_code(entry.get("error")),
            })
    return trace


FRIENDLY = {
    "LLM_TIMEOUT": "I'm taking too long to answer. Please try again.",
    "LLM_RATE_LIMITED": "I'm getting too many requests right now. Please try again in a minute.",
    "LLM_UNAVAILABLE": "I can't reach my language service right now. Please try again soon.",
    "MCP_UNAVAILABLE": "The ordering service isn't responding right now.",
}
UNCONFIRMED_ORDER = ("I couldn't confirm whether your order was placed. Confirming the same preview again is safe: "
                     "it can create only one order.")

def get_conversation(session: Session, user: User, conversation_id: uuid.UUID | None,
                     lock: bool = True,
                     on_created: Callable[[uuid.UUID], None] | None = None) -> Conversation:
    if conversation_id is None:
        created = Conversation(user_id=user.id, state={})
        session.add(created)
        session.flush()
        if on_created:
            on_created(created.id)
        session.commit()  # release the foreign-key lock on the user row: tool calls need to lock that row
        conversation_id = created.id
    query = select(Conversation).where(Conversation.id == conversation_id, Conversation.user_id == user.id)
    found = session.scalar((query.with_for_update() if lock else query).execution_options(populate_existing=True))
    if found is None:
        raise CommerceError("CONVERSATION_NOT_FOUND", 404)
    conv = found
    return conv

def adopt_order(session: Session, user: User, state: ConversationState) -> dict[str, Any] | None:
    """If the waiting preview already produced an order (its response was lost), record that."""
    if state.pending is None:
        return None
    found = c.order_for_confirmation(session, user, state.pending.confirmation_id)
    if found:
        state.phase, state.pending, state.last_order_id = "PLACED", None, str(found["order_id"])
        state.known_orders = [*dict.fromkeys([*state.known_orders, state.last_order_id])][-20:]
    return found

def order_card(found: dict[str, Any]) -> dict[str, Any]:
    return {"order_id": str(found["order_id"]), "status": found["order_status"], "total_paise": found["total_paise"]}

def explain_failure(session: Session, user: User, settings: Settings, t: o.Turn, category: str) -> str:
    """A turn stopped part-way. Say only what the database shows."""
    c.lock_user(session, user)  # wait for a tool call that is still committing
    state = t.state
    base = FRIENDLY.get(category, "Something went wrong on my side.")
    if found := adopt_order(session, user, state):
        t.cards = {"order": order_card(found)}
        return f"{base} I checked your orders: {prompts.render_placed(found | {'replayed': False})}"
    cart = c.view_cart(session, user, settings)
    state.cart_items, state.cart_version = len(cart["items"]), cart["version"]
    t.cards["cart"] = o.cart_card(cart)
    if t.uncertain == "place_order":
        return f"{base} {UNCONFIRMED_ORDER}"
    if t.uncertain == "add_to_cart":
        return (f"{base} I couldn't confirm whether the item was added. {prompts.render_cart(cart)} "
                "Please check it before adding again.")
    if t.uncertain == "cancel_order":
        order = c.track_order(session, user, uuid.UUID(t.uncertain_order))
        if order["status"] == "CANCELLED":
            return f"{base} I checked: {prompts.render_status(order)}"
        return f"{base} I couldn't confirm the cancellation. {prompts.render_status(order)} Please check again."
    if t.uncertain == "preview_order":
        return f"{base} I couldn't confirm that a preview was prepared. Please ask for it again."
    if "add_to_cart" in t.done:
        return f"{base} Your cart was updated before this happened. {prompts.render_cart(cart)}"
    if t.reports:
        return " ".join([base, *t.reports])
    return f"{base} Nothing was changed."

def report_interrupted(session: Session, user: User, settings: Settings, message: str,
                       conversation_id: uuid.UUID | None,
                       on_created: Callable[[uuid.UUID], None]) -> dict[str, Any]:
    """An earlier attempt at this request died. Do not run it again: report the current state."""
    conv = get_conversation(session, user, conversation_id, on_created=on_created)
    state = ConversationState.model_validate(conv.state or {})
    c.lock_user(session, user)
    found = adopt_order(session, user, state)
    cart = c.view_cart(session, user, settings)
    state.cart_items, state.cart_version = len(cart["items"]), cart["version"]
    cards: dict[str, Any] = {"cart": o.cart_card(cart)}
    parts = ["That request was interrupted, so I have not run it again."]
    if found:
        cards["order"] = order_card(found)
        parts.append(prompts.render_placed(found | {"replayed": False}))
    elif state.pending and (policy.is_first_confirmation(message) or policy.is_second_confirmation(message)):
        parts.append(UNCONFIRMED_ORDER)
    for order_id in state.known_orders[-3:]:
        if not found or order_id != str(found["order_id"]):
            parts.append(prompts.render_status(c.track_order(session, user, uuid.UUID(order_id))))
    parts += [prompts.render_cart(cart), "Please check this before asking again."]
    reply = " ".join(parts)
    received = datetime.now(UTC)
    session.add_all([Message(conversation_id=conv.id, role="user", content=message[:4000], created_at=received),
                     Message(conversation_id=conv.id, role="assistant", content=reply[:4000],
                             created_at=received + timedelta(microseconds=1))])
    conv.state = json.loads(state.model_dump_json())
    conv.updated_at = received
    session.flush()
    return {"conversation_id": conv.id, "turn_id": str(uuid.uuid4()), "reply": reply, "phase": state.phase,
            "cards": cards, "notices": [], "tool_trace": [], "error": "INTERRUPTED"}

def redact(content: str) -> str:
    """Order previews are kept in history; a model has no use for the delivery address."""
    return re.sub(r"(?m)^Deliver to: .*$", "Deliver to: (saved address)", content)

def dish_facts(session: Session, settings: Settings, ref: str) -> tuple[str, list[str] | None] | None:
    key = resolve(session, settings, Dish, ref)
    dish = session.get(Dish, key) if key else None
    return (dish.name, dish.allergens) if dish else None

def dish_eta(session: Session, settings: Settings, user: User, ref: str) -> int | None:
    key = resolve(session, settings, Dish, ref)
    dish = session.get(Dish, key) if key else None
    if dish is None:
        return None
    return c.eta([dish.prep_minutes], c.travel_minutes(dish.restaurant, profile_of(session, user), settings))

def _jsonable(value: Any) -> dict[str, Any]:
    return dict(jsonable_encoder(value))


def run_local_tool(session: Session, user: User, settings: Settings, name: str,
                   args: dict[str, Any], now: datetime) -> tuple[bool, dict[str, Any]]:
    """In-process authenticated tool executor for internal Genie turns.

    Runs against the already-authenticated request session & user with savepoint isolation
    for mutations, avoiding the 5-HTTP-request loopback overhead of calling /mcp over localhost.
    External MCP clients continue to use /mcp unchanged.
    """
    try:
        with session.begin_nested():
            if name == "search_restaurants":
                res = catalog.search(
                    session, user, settings,
                    city=args.get("city"),
                    cuisine=args.get("cuisine"),
                    vegetarian_only=bool(args.get("vegetarian_only", False)),
                    max_price_paise=args.get("max_price_paise"),
                    min_rating=args.get("min_rating"),
                    max_eta_minutes=args.get("max_eta_minutes"),
                    open_only=bool(args.get("open_only", True)),
                    sort=str(args.get("sort", "rating")),
                    limit=int(args.get("limit", 10)),
                    offset=int(args.get("offset", 0)),
                    query_text=args.get("query"),
                )
            elif name == "get_menu":
                res = catalog.menu(session, user, settings, args["restaurant_id"])
            elif name == "add_to_cart":
                req_id = uuid.UUID(str(args["request_id"])) if args.get("request_id") else None
                res = add_once(
                    session, user, settings, now, req_id,
                    args["dish_id"], int(args.get("quantity", 1)),
                    bool(args.get("replace_cart", False)), args.get("max_total_paise"),
                )
            elif name == "view_cart":
                res = c.view_cart(session, user, settings)
            elif name == "preview_order":
                res = c.preview_order(session, user, settings, now, args.get("max_total_paise"))
            elif name == "place_order":
                res = c.place_order(session, user, settings, now, args["confirmation_id"], args.get("approval_id"))
            elif name == "track_order":
                res = c.track_order(session, user, uuid.UUID(str(args["order_id"])), args.get("after"))
            elif name == "cancel_order":
                oid = uuid.UUID(str(args["order_id"]))
                c.cancel_order(session, user, oid, now)
                session.flush()
                res = c.track_order(session, user, oid)
            else:
                return True, {"error": {"code": "UNKNOWN_TOOL"}}
        return False, _jsonable(res)
    except CommerceError as exc:
        return True, {"error": {"code": exc.code, **_jsonable(exc.extra)}}
    except SQLAlchemyError as exc:
        log.warning("local tool unavailable: %s (%s)", name, type(exc).__name__)
        return True, {"error": {"code": "SERVICE_UNAVAILABLE"}}


def handle_chat(session: Session, user: User, token: str, settings: Settings, provider: LLMProvider, message: str,
                conversation_id: uuid.UUID | None = None, action: dict[str, Any] | None = None,
                now: datetime | None = None,
                on_created: Callable[[uuid.UUID], None] | None = None,
                city: str | None = None) -> dict[str, Any]:
    turn_id, clock = str(uuid.uuid4()), time.monotonic()
    received = datetime.now(UTC)
    message = " ".join(message.split())[: settings.agent_max_message_chars]
    # row lock: one turn per conversation at a time
    conv = get_conversation(session, user, conversation_id, on_created=on_created)
    state = ConversationState.model_validate(conv.state or {})
    if city:
        matched_city = next((name for name in settings.cities if name.lower() == city.strip().lower()), None)
        if matched_city:
            state.soft["selected_city"] = matched_city
    recovered = adopt_order(session, user, state)
    profile = profile_of(session, user)
    active_city = str(state.soft.get("selected_city") or profile.city)
    history = [{"role": m.role, "content": redact(m.content)} for m in reversed(session.scalars(
        select(Message).where(Message.conversation_id == conv.id, Message.role.in_(("user", "assistant")))
        .order_by(Message.created_at.desc(), Message.id.desc()).limit(10)).all())]
    t = o.Turn(token=token, settings=settings, provider=provider, state=state, message=message,
               now=now or datetime.now(UTC),
               profile={"diet": profile.diet, "allergens": profile.allergens, "city": active_city,
                        "default_budget_paise": profile.default_budget_paise})
    t.lookup = lambda ref: dish_facts(session, settings, ref)
    t.eta_lookup = lambda ref: dish_eta(session, settings, user, ref)
    if settings.local_tool_executor:
        t.executor = lambda name, args: run_local_tool(session, user, settings, name, args, t.now)
    error: str | None = None
    try:
        confirming = policy.is_first_confirmation(message) or policy.is_second_confirmation(message)
        if recovered and confirming and not action:
            t.cards["order"] = order_card(recovered)
            reply = prompts.render_placed(recovered)
        else:
            command = None if action else cart_commands.parse(message)
            handled = cart_commands.apply(session, user, settings, t, command, t.now) if command else None
            reply = handled if handled is not None else asyncio.run(o.run_turn(t, history, action))
            if recovered:  # an order whose response was lost: always tell the user
                t.cards.setdefault("order", order_card(recovered))
                reply = f"{prompts.render_placed(recovered | {'replayed': False})} {reply}"
    except AgentError as exc:
        error = exc.category
        log.warning("turn stopped: %s (%s)", exc.category, exc)
        reply = explain_failure(session, user, settings, t, error)
    except Exception as exc:  # noqa: BLE001 - never leak internals to the user
        error = "INTERNAL"
        log.error("turn failed: %s", type(exc).__name__)
        reply = explain_failure(session, user, settings, t, error)
    # Explicit, strictly increasing timestamps: now() is the transaction start, identical for both rows.
    replied = max(datetime.now(UTC), received + timedelta(microseconds=1))
    session.add_all([Message(conversation_id=conv.id, role="user", content=message[:4000], created_at=received),
                     Message(conversation_id=conv.id, role="assistant", content=reply[:4000], created_at=replied)])
    conv.state = json.loads(state.model_dump_json())
    conv.updated_at = datetime.now(UTC)
    session.flush()
    log.info(json.dumps({"conversation": str(conv.id), "turn": turn_id, "provider": provider.name,
                         "model": provider.model, "tools": t.log, "model_ms": t.model_ms,
                         "llm_calls": t.llm_calls, "deterministic": t.deterministic,
                         "retries": t.retries,
                         "total_ms": int((time.monotonic() - clock) * 1000), "error": error, "usage": t.usage or None}))
    return {"conversation_id": conv.id, "turn_id": turn_id, "reply": reply, "phase": state.phase,
            "cards": t.cards, "notices": t.notices, "tool_trace": sanitize_tool_trace(t.log), "error": error}
