"""One conversation turn. Order of authority: application policy > backend (via MCP) > model."""
import asyncio
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.agent import exclusions, policy, prompts, tool_registry
from app.agent import query_processor as qp
from app.agent.exceptions import PolicyViolation, ToolUnavailable
from app.agent.intent_parser import parse
from app.agent.state import ConversationState, Pending
from app.core.config import Settings
from app.mcp.client import call_tool
from app.providers.provider import LLMProvider, ToolCall, timed

PERMITS = {"veg": {"veg", "jain"}, "jain": {"jain"}, "eggetarian": {"veg", "jain", "eggetarian"},
           "nonveg": {"veg", "jain", "eggetarian", "nonveg"}}

MUTATING = {"add_to_cart", "preview_order", "place_order", "cancel_order"}

ToolExecutor = Callable[[str, dict[str, Any]], tuple[bool, dict[str, Any]]]


@dataclass
class Turn:
    token: str
    settings: Settings
    provider: LLMProvider
    state: ConversationState
    profile: dict[str, Any]
    message: str
    now: datetime
    log: list[dict[str, Any]] = field(default_factory=list)
    cards: dict[str, Any] = field(default_factory=dict)
    notices: list[str] = field(default_factory=list)
    seen: set[str] = field(default_factory=set)
    tool_calls: int = 0
    placed: bool = False
    preview_created: bool = False
    usage: dict[str, int] = field(default_factory=dict)
    model_ms: int = 0
    retries: int = 0
    done: list[str] = field(default_factory=list)        # mutations the backend reported as successful
    uncertain: str | None = None                         # mutation whose outcome is unknown
    uncertain_order: str | None = None
    reports: list[str] = field(default_factory=list)     # order statements rendered from backend results
    cart_after_add: dict[str, Any] | None = None         # the backend's cart after a successful add
    add_failures: list[str] = field(default_factory=list)
    add_refused: bool = False                            # an add the application rejected before the backend
    lookup: exclusions.Lookup = lambda _: None           # dish facts, for constraints stated in chat
    eta_lookup: Callable[[str], int | None] = lambda _: None  # dish id -> computed eta_minutes
    eta_refused: bool = False
    executor: ToolExecutor | None = None                 # optional in-process authenticated service executor
    llm_calls: int = 0                                   # external/provider model round count for telemetry
    deterministic: bool = False                          # True when answered without invoking provider.complete()

async def tool(t: Turn, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    start = time.monotonic()
    try:
        if t.executor is not None:
            failed, data = t.executor(name, args)
        else:
            failed, data = await call_tool(t.settings.mcp_url, t.token, name, args, t.settings.mcp_timeout)
        # An unclassified or storage failure can happen after a commit, so it proves nothing.
        if failed and name in MUTATING and code_of(data) in ("ERROR", "SERVICE_UNAVAILABLE"):
            raise ToolUnavailable("outcome unknown")
    except ToolUnavailable:
        if name in MUTATING:
            t.uncertain, t.uncertain_order = name, args.get("order_id")
        raise
    if not failed and name in MUTATING:
        t.done.append(name)
    elapsed = timed(start)
    t.state.note_tool(name, not failed, elapsed)
    entry: dict[str, Any] = {"tool": name, "ok": not failed, "ms": elapsed}
    if failed:
        entry["error"] = code_of(data)
    t.log.append(entry)
    return failed, data

def code_of(data: dict[str, Any]) -> str:
    return str(data.get("error", {}).get("code", "ERROR"))

def reason(code: str) -> str:
    return prompts.REASONS.get(code, "that didn't work")

def cart_card(cart: dict[str, Any]) -> dict[str, Any]:
    keep = ("name", "quantity", "unit_price_paise", "block_reason")
    return {"items": [{k: i.get(k) for k in keep} for i in cart.get("items", [])],
            **{k: cart.get(k) for k in ("subtotal_paise", "delivery_fee_paise", "packaging_fee_paise",
                                        "tax_paise", "total_paise", "version")}}

def apply(t: Turn, name: str, failed: bool, data: dict[str, Any]) -> None:
    """Update authoritative state and UI cards from a backend result."""
    s = t.state
    if failed:
        t.notices.append(f"{name}: {reason(code_of(data))}")
        if name == "add_to_cart":
            t.add_failures.append(reason(code_of(data)))
        if name in ("track_order", "cancel_order"):
            verb = "cancel" if name == "cancel_order" else "check"
            t.reports.append(f"I couldn't {verb} that order because {reason(code_of(data))}.")
        return
    if name == "search_restaurants":
        keep = ("id", "name", "cuisine", "rating", "from_price_paise", "eta_minutes")
        t.cards["restaurants"] = [{k: r.get(k) for k in keep} for r in data.get("items", [])[:10]]
        s.shown_restaurants = [{"position": n, "id": r["id"], "name": prompts.clean(r["name"])}
                               for n, r in enumerate(data.get("items", [])[:8], 1)]
        matches = [
            {
                "id": d["id"],
                "name": prompts.clean(d["name"]),
                "price_paise": d["price_paise"],
                "diet": d.get("diet"),
                "spice_level": d.get("spice_level"),
                "eligible": True,
                "why_not": None,
                "restaurant_id": d.get("restaurant_id") or r["id"],
                "restaurant_name": prompts.clean(d.get("restaurant_name") or r["name"]),
                "restaurant": prompts.clean(d.get("restaurant_name") or r["name"]),
                "eta_minutes": d.get("eta_minutes") if d.get("eta_minutes") is not None else r.get("eta_minutes"),
            }
            for r in data.get("items", [])[:8]
            for d in r.get("matching_dishes", [])[:5]
        ]
        if matches:
            t.cards["dishes"] = matches[:15]
            s.shown_dishes = [
                {
                    "position": n,
                    "id": d["id"],
                    "name": d["name"],
                    "price_paise": d["price_paise"],
                    "restaurant_id": d["restaurant_id"],
                    "restaurant": d["restaurant"],
                    "diet": d.get("diet"),
                    "spice_level": d.get("spice_level"),
                    "eta_minutes": d.get("eta_minutes"),
                }
                for n, d in enumerate(matches[:18], 1)
            ]
        s.last_context_at = t.now
        s.last_city = str(s.soft.get("selected_city") or t.profile.get("city") or "")
    elif name == "get_menu":
        t.cards["restaurant"] = {"id": data["restaurant"]["id"], "name": data["restaurant"]["name"]}
        s.last_restaurant_id = str(data["restaurant"]["id"])
        s.last_context_at = t.now
        t.cards["dishes"] = [{"id": d["id"], "name": d["name"], "price_paise": d["price_paise"], "diet": d["diet"],
                              "spice_level": d["spice_level"], "eligible": d["eligible"],
                              "why_not": None if d["eligible"] else reason(d["block_reason"] or "DISH_UNAVAILABLE")}
                             for d in data.get("dishes", [])[:40]]
        s.shown_dishes = [{"position": n, "id": d["id"], "name": prompts.clean(d["name"]),
                           "price_paise": d["price_paise"], "restaurant": prompts.clean(data["restaurant"]["name"])}
                          for n, d in enumerate([d for d in data.get("dishes", []) if d["eligible"]][:25], 1)]
    elif name in ("add_to_cart", "view_cart"):
        s.cart_items, s.cart_version = len(data.get("items", [])), data.get("version")
        s.restaurant_id = str(data["restaurant_id"]) if data.get("restaurant_id") else None
        t.cards["cart"] = cart_card(data)
        if name == "add_to_cart":
            s.invalidate_pending()          # any cart edit voids an earlier preview
            t.cart_after_add = data
        elif s.pending is None and s.phase != "AWAITING_CONFIRMATION":
            s.phase = "CART_READY" if s.cart_items else "IDLE"
    elif name == "preview_order":
        p = data
        s.pending = Pending(confirmation_id=p["confirmation_id"], expires_at=p["expires_at"],
                            cart_version=p["cart_version"], total_paise=p["total_paise"],
                            high_value=bool(p["requires_high_value_approval"]),
                            preview={k: v for k, v in p.items() if k not in ("confirmation_id", "expires_at")})
        s.phase = "AWAITING_CONFIRMATION"
        t.preview_created = True
        t.cards["preview"] = {**s.pending.preview, "expires_at": str(p["expires_at"])}
    elif name in ("track_order", "cancel_order"):
        s.known_orders = [*dict.fromkeys([*s.known_orders, str(data["order_id"])])][-20:]
        t.cards["order"] = {k: data.get(k) for k in ("order_id", "status", "total_paise", "eta_minutes", "events")}
        t.reports.append(prompts.render_status(data))

def eta_limit(t: Turn) -> int | None:
    val = t.state.soft.get("max_eta_minutes")
    return val if type(val) is int and val > 0 else None

def eta_block(t: Turn, dish_id: str) -> str | None:
    cap = eta_limit(t)
    if cap is None:
        return None
    minutes = t.eta_lookup(dish_id)
    if minutes is None:
        return f"its delivery time can't be verified against your {cap}-minute limit"
    if minutes > cap:
        return f"its estimated delivery time ({minutes} min) exceeds your {cap}-minute limit"
    return None

def screen_eta(t: Turn, name: str, data: dict[str, Any]) -> dict[str, Any]:
    """Mark menu dishes that exceed the user's requested delivery ETA as ineligible."""
    cap = eta_limit(t)
    if name != "get_menu" or cap is None:
        return data
    dishes = []
    for d in data.get("dishes", []):
        minutes = d.get("eta_minutes")
        if d.get("eligible") and (minutes is None or minutes > cap):
            dishes.append({**d, "eligible": False, "block_reason": "ETA_EXCEEDED"})
        else:
            dishes.append(d)
    return {**data, "dishes": dishes}

def with_budget(t: Turn, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """A budget, city, or ETA limit the user stated holds across tool calls even if the model omits it."""
    updated = dict(args)
    budget = t.state.hard.get("budget_paise")
    if budget and name in ("add_to_cart", "preview_order") and "max_total_paise" not in updated:
        updated["max_total_paise"] = budget
    if name == "search_restaurants":
        cap = eta_limit(t)
        if cap is not None and "max_eta_minutes" not in updated:
            updated["max_eta_minutes"] = cap
        selected_city = t.state.soft.get("selected_city")
        if selected_city and "city" not in updated:
            updated["city"] = str(selected_city)
    return updated

async def refresh(t: Turn) -> None:
    """Re-read the real cart; drop a preview that expired or whose cart changed."""
    s = t.state
    failed, cart = await tool(t, "view_cart", {})
    if failed:
        return
    s.cart_items, s.cart_version = len(cart.get("items", [])), cart.get("version")
    s.restaurant_id = str(cart["restaurant_id"]) if cart.get("restaurant_id") else None
    t.cards["cart"] = cart_card(cart)
    if s.phase == "PLACED":
        s.phase = "IDLE"
    if s.pending and (s.pending.cart_version != cart.get("version") or t.now >= s.pending.expires_at):
        s.invalidate_pending()
        t.notices.append("The earlier preview is no longer valid (it expired or your cart changed).")
    if s.pending is None:
        s.phase = "CART_READY" if s.cart_items else "IDLE"

async def cart_conflict(t: Turn) -> str | None:
    """A cart line that breaks something the user said in this conversation."""
    hard = t.state.hard
    cap = eta_limit(t)
    if not (hard.get("allergies") or hard.get("exclusions") or cap is not None):
        return None
    failed, cart = await tool(t, "view_cart", {})
    if failed:
        return "I couldn't check your cart against your requested constraints"
    for item in cart.get("items", []):
        if word := exclusions.blocked(hard, t.lookup, str(item["dish_id"])):
            return f"{prompts.clean(item['name'])} is in your cart, but {exclusions.why(word)}"
        if why := eta_block(t, str(item["dish_id"])):
            return f"{prompts.clean(item['name'])} is in your cart, but {why}"
    return None

async def make_preview(t: Turn, args: dict[str, Any] | None = None) -> str | None:
    """Ask the backend for a preview. Returns the reply text (rendered by the application) or None."""
    if why := await cart_conflict(t):
        t.state.invalidate_pending()
        return f"I can't prepare that order: {why}. Nothing was placed."
    failed, data = await tool(t, "preview_order", with_budget(t, "preview_order", args or {}))
    if failed:
        return f"I can't prepare that order because {reason(code_of(data))}."
    apply(t, "preview_order", False, data)
    p = t.state.pending
    assert p is not None
    return prompts.render_preview(p.preview, p.high_value, p.expires_at)

async def confirm(t: Turn, second: bool) -> str:
    s = t.state
    p = s.pending
    assert p is not None
    if why := await cart_conflict(t):
        s.invalidate_pending()
        return f"I haven't placed anything: {why}."
    args = {"confirmation_id": p.confirmation_id}
    if second and p.approval_id:
        args["approval_id"] = p.approval_id
    failed, data = await tool(t, "place_order", args)
    if not failed and data.get("status") == "PLACED":
        s.phase, s.pending, s.last_order_id = "PLACED", None, str(data["order_id"])
        s.known_orders = [*dict.fromkeys([*s.known_orders, s.last_order_id])][-20:]
        t.cards["order"] = {"order_id": s.last_order_id, "status": data.get("order_status") or "PLACED",
                            "total_paise": data["total_paise"]}
        t.placed = True
        return prompts.render_placed(data)
    if not failed and data.get("status") == "HIGH_VALUE_APPROVAL_REQUIRED":
        p.approval_id = data["approval_id"]
        s.phase = "AWAITING_SECOND_CONFIRMATION"
        return prompts.render_second(p.total_paise)
    code = code_of(data)
    s.invalidate_pending()
    if code in ("CONFIRMATION_EXPIRED", "CONFIRMATION_STALE") and s.cart_items:
        fresh = await make_preview(t)
        return f"I haven't placed anything because {reason(code)}. " + (fresh or "")
    return f"I haven't placed the order because {reason(code)}."

def notes_for(t: Turn) -> list[str]:
    s, notes = t.state, list(t.notices)
    want = s.hard.get("requested_diet")
    if want and want not in PERMITS.get(t.profile["diet"], set()):
        notes.append(f"The user asked for {want} but the saved diet is {t.profile['diet']}. Decline politely, offer "
                     "a compatible option, and do not change the profile.")
    if want == "jain" and t.profile["diet"] != "jain":
        notes.append("Only choose dishes with jain_friendly true for this request; the profile is unchanged.")
    cap = s.hard.get("budget_paise") or t.profile.get("default_budget_paise")
    if cap:
        fees = t.settings.delivery_fee_paise + t.settings.packaging_fee_paise
        notes.append(f"Total budget {cap} paise includes fees {fees} paise and {t.settings.tax_percent}% tax, so "
                     f"the dishes together (price x quantity) may cost at most "
                     f"{max(0, (cap - fees) * 100 // (100 + t.settings.tax_percent))} paise.")
    if s.hard.get("allergies") or s.hard.get("exclusions"):
        notes.append("The application blocks dishes that break the stated allergies or exclusions.")
    if cap := eta_limit(t):
        notes.append(f"The application blocks dishes whose estimated delivery time exceeds {cap} minutes.")
    if selected_city := s.soft.get("selected_city"):
        notes.append(f"Active selected city for discovery is {selected_city}. Search only in {selected_city}.")
    if s.phase == "AWAITING_CONFIRMATION":
        notes.append("A preview is waiting for the user's confirmation, handled by the application.")
    if s.phase not in ("AWAITING_CONFIRMATION", "AWAITING_SECOND_CONFIRMATION"):
        notes.append("No preview is pending: nothing can be placed right now.")
    return notes

async def model_turn(t: Turn, history: list[dict[str, Any]]) -> str:
    s, cfg = t.state, t.settings
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": prompts.SYSTEM_PROMPT},
        {"role": "system", "content": prompts.state_block(s, t.profile, notes_for(t))},
        *prompts.memory(s), *history, {"role": "user", "content": t.message}]
    specs = tool_registry.specs()
    text = ""
    for _ in range(cfg.agent_max_rounds):
        start = time.monotonic()
        t.llm_calls += 1
        reply = await t.provider.complete(messages, specs)
        t.model_ms += timed(start)
        t.retries += reply.retries
        for k, v in reply.usage.items():
            t.usage[k] = t.usage.get(k, 0) + v
        text = reply.text
        if not reply.tool_calls:
            break
        messages.append({"role": "assistant", "content": reply.text or None,
                         **({"_raw": reply.raw} if reply.raw else {}), "tool_calls": [
            {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": json.dumps(c.arguments)}}
            for c in reply.tool_calls]})
        if len(reply.tool_calls) > 1 and all(c.name not in MUTATING for c in reply.tool_calls):
            outputs = await asyncio.gather(*(run_call(t, call) for call in reply.tool_calls))
            for call, output in zip(reply.tool_calls, outputs, strict=True):
                messages.append({"role": "tool", "tool_call_id": call.id, "content": output})
        else:
            for call in reply.tool_calls:
                messages.append({"role": "tool", "tool_call_id": call.id,
                                 "content": await run_call(t, call)})
        if t.preview_created:
            break
    else:
        t.log.append({"error": "MAX_ROUNDS"})
        text = "I'm having trouble finishing that. Could you rephrase it or try a simpler request?"
    return await compose(t, text)

async def compose(t: Turn, text: str) -> str:
    """Pick the reply. Whatever changed, or failed to, is worded by the application from backend results."""
    s = t.state
    failed_adds = [f"I couldn't add an item because {why}." for why in dict.fromkeys(t.add_failures)]
    if t.preview_created and s.pending:
        preview = prompts.render_preview(s.pending.preview, s.pending.high_value, s.pending.expires_at)
        return "\n".join([*failed_adds, preview])
    results = list(failed_adds)
    if t.cart_after_add is not None:
        results += ["I added that to your cart.", prompts.render_cart(t.cart_after_add)]
    elif t.add_refused and not failed_adds:
        results.append("I didn't add anything to your cart.")
    elif t.eta_refused and t.cart_after_add is None:
        results.append("Would you like an alternative option with a longer delivery time?")
    if results and not t.reports and (policy.PLACE_ASK.search(t.message) or policy.ORDER_CLAIM.search(text)):
        results.append("I haven't placed any order.")
    if results or t.reports:  # the model's wording is discarded
        return " ".join([*results, *t.reports])
    if policy.ORDER_QUESTION.search(t.message):
        return await order_answer(t)
    reply, cart_claim = policy.check_reply(text.strip() or "What would you like next?")
    if cart_claim and "cart" in t.cards:
        reply += " " + prompts.render_cart(t.cards["cart"])
    # These depend on what the user asked and what ran, not on how the model worded its answer.
    if policy.ADD_ASK.search(t.message) and "haven't placed" not in reply:
        reply += " Nothing has been added to your cart."
    if policy.PLACE_ASK.search(t.message) and "haven't placed" not in reply:
        reply += " I haven't placed any order."
    return reply

async def order_answer(t: Turn) -> str:
    """The user asked about an order and the model looked nothing up: the application does."""
    prefix = "I haven't cancelled anything. " if policy.CANCEL.search(t.message) else ""
    if t.state.pending and policy.CANCEL.search(t.message):
        return "I haven't cancelled or placed anything. A preview is waiting, and it needs your confirmation."
    if policy.CANCEL.search(t.message):
        prefix += "To cancel a placed order, say “cancel my order”. "
    if not t.state.known_orders:
        return prefix + "I have no order from this conversation to check, so I can't report a status."
    failed, data = await tool(t, "track_order", {"order_id": t.state.known_orders[-1]})
    apply(t, "track_order", failed, data)
    return prefix + " ".join(t.reports)

async def run_call(t: Turn, call: ToolCall) -> str:
    def refuse(code: str, message: str) -> str:
        t.log.append({"tool": call.name[:40], "rejected": code})
        return prompts.wrap_tool_result(call.name, {"error": {"code": code, "message": message}})
    try:
        policy.check_tool_call(call.name, call.arguments, t.state.known_orders, t.message)
        args = tool_registry.validate(call.name, call.arguments)
        if call.name == "add_to_cart" and (word := exclusions.blocked(t.state.hard, t.lookup, args["dish_id"])):
            t.add_failures.append(exclusions.why(word))  # the user is told why, in the application's words
            raise PolicyViolation(exclusions.why(word))
        if call.name == "add_to_cart" and (why := eta_block(t, args["dish_id"])):
            t.add_failures.append(why)
            t.eta_refused = True
            raise PolicyViolation(why)
        if call.name == "cancel_order" and t.state.pending and not policy.names_earlier_order(t.message):
            raise PolicyViolation("a preview is waiting, so it is unclear what should be cancelled")
    except PolicyViolation as exc:
        t.add_refused = t.add_refused or call.name == "add_to_cart"
        return refuse("REJECTED_BY_POLICY", str(exc))
    if call.name == "preview_order" and (why := await cart_conflict(t)):
        return refuse("REJECTED_BY_POLICY", why)
    args = with_budget(t, call.name, args)
    key = call.name + json.dumps(args, sort_keys=True)
    if key in t.seen:
        return refuse("DUPLICATE_CALL", "an identical call was already made this turn")
    if t.tool_calls >= t.settings.agent_max_tool_calls:
        return refuse("TOOL_LIMIT", "too many tool calls this turn")
    t.seen.add(key)
    t.tool_calls += 1
    failed, data = await tool(t, call.name, args)
    if not failed:
        data = exclusions.screen(t.state.hard, t.lookup, call.name, data)
        data = screen_eta(t, call.name, data)
    apply(t, call.name, failed, data)
    return prompts.wrap_tool_result(call.name, data)

def _needs_cart_refresh(s: ConversationState, message: str, action: dict[str, Any] | None) -> bool:
    if action is not None or s.pending is not None or s.cart_items > 0 or s.phase != "IDLE":
        return True
    if policy.is_first_confirmation(message) or policy.is_second_confirmation(message):
        return True
    return bool(re.search(r"\b(cart|checkout|preview|order|place|cancel|track|status|add|remove|clear)\b",
                          message.lower()))


def _render_search_reply(pq: qp.ParsedQuery, items: list[dict[str, Any]], total: int,
                         was_fallback: bool = False) -> str:
    if items:
        dishes = [d for r in items[:6] for d in (r.get("matching_dishes") or [])[:4]]
        if dishes:
            shown_summary = "; ".join(
                f"{d['name']} at {d.get('restaurant_name') or 'restaurant'} ({prompts.inr(d['price_paise'])})"
                for d in dishes[:5]
            )
            if pq.availability_question:
                lead = f"Yes! {dishes[0]['name'].split(' (')[0]} is available."
            else:
                lead = f"I found {len(dishes)} matching dish options:"
            return (
                f"{lead} {shown_summary}. "
                "Tap Add on a dish card or tell me which one to add, for example 'add the cheapest one'."
            )
        names = ", ".join(str(i["name"]) for i in items[:4])
        if was_fallback:
            return (
                f"That dish isn't available right now in this city. Here are available alternatives "
                f"you can explore: {names}. Tap Menu on any card to pick a dish."
            )
        return (
            f"I found {total or len(items)} open options: {names}. "
            "Tap Menu on a card to browse dishes, or name a dish to search across restaurants."
        )
    if pq.dish_query:
        return (
            f"I couldn't find '{pq.dish_query}' among currently eligible dishes in this city. "
            "Try another dish or browse Discover for more options."
        )
    return "I couldn't find a match in this city. Try a different dish, budget, or cuisine."


async def try_deterministic(t: Turn) -> str | None:
    """Resolve high-confidence intents locally without calling an external LLM."""
    s = t.state
    fresh = bool(s.shown_dishes) and s.context_fresh(t.now)
    pq = qp.analyze(t.message, has_shown_dishes=fresh)
    if pq.confidence != "high":
        return None

    if pq.intent == "select_cheapest":
        best = min(s.shown_dishes, key=lambda d: int(d.get("price_paise") or 0))
        s.selected_dish_id = str(best["id"])
        t.deterministic = True
        return (
            f"The cheapest match is {best['name']} from {best.get('restaurant', 'the listed restaurant')} "
            f"at {prompts.inr(int(best['price_paise']))}. Say 'add it' or tap Add on the card to put it in your cart."
        )

    if pq.intent == "filter_shown" and pq.max_price_paise is not None:
        cap = pq.max_price_paise
        matched = sorted(
            [d for d in s.shown_dishes if int(d.get("price_paise") or 0) <= cap],
            key=lambda d: int(d.get("price_paise") or 0),
        )
        t.deterministic = True
        if not matched:
            return f"None of the previously shown dishes are under {prompts.inr(cap)}. Want me to search again?"
        t.cards["dishes"] = [
            {
                "id": d["id"], "name": d["name"], "price_paise": d["price_paise"],
                "diet": d.get("diet"), "spice_level": d.get("spice_level"), "eligible": True, "why_not": None,
                "restaurant_id": d.get("restaurant_id"), "restaurant_name": d.get("restaurant"),
                "eta_minutes": d.get("eta_minutes"),
            }
            for d in matched[:15]
        ]
        summary = "; ".join(
            f"{d['name']} ({prompts.inr(int(d['price_paise']))})" for d in matched[:5]
        )
        return f"From the previous results under {prompts.inr(cap)}: {summary}. Say which one to add."

    if pq.intent == "add_from_shown":
        pick: dict[str, Any] | None = None
        if pq.is_cheapest:
            pick = min(s.shown_dishes, key=lambda d: int(d.get("price_paise") or 0))
        elif pq.position is not None and pq.position <= len(s.shown_dishes):
            pick = s.shown_dishes[pq.position - 1]
        elif pq.dish_query:
            hits = [d for d in s.shown_dishes if qp.dish_matches_query(str(d.get("name", "")), pq.dish_query)]
            pick = hits[0] if hits else None
        elif pq.pronoun:
            pick = s.shown_dishes[0]
        if pick is None:
            return None
        s.selected_dish_id = str(pick["id"])
        t.deterministic = True
        dish_id = str(pick["id"])
        if word := exclusions.blocked(s.hard, t.lookup, dish_id):
            t.add_refused = True
            return f"I didn't add that because {exclusions.why(word)}."
        if why := eta_block(t, dish_id):
            t.add_refused = True
            t.eta_refused = True
            return f"I didn't add that because {why}. Would you like an alternative option with a longer delivery time?"
        args = with_budget(t, "add_to_cart", {"dish_id": dish_id, "quantity": pq.quantity})
        failed, data = await tool(t, "add_to_cart", args)
        apply(t, "add_to_cart", failed, data)
        if failed:
            return f"I couldn't add that because {reason(code_of(data))}."
        return f"I added that to your cart. {prompts.render_cart(data)}"

    if pq.intent == "view_cart":
        t.deterministic = True
        failed, data = await tool(t, "view_cart", {})
        apply(t, "view_cart", failed, data)
        if failed:
            return f"I couldn't check your cart because {reason(code_of(data))}."
        return prompts.render_cart(data)

    if pq.intent == "preview_order":
        t.deterministic = True
        preview_args = {"max_total_paise": pq.max_price_paise} if pq.max_price_paise is not None else None
        return await make_preview(t, preview_args)

    if pq.intent in ("dish_search", "cuisine_search", "restaurant_search"):
        t.deterministic = True
        city = str(s.soft.get("selected_city") or "") or None
        raw_args = pq.search_args(city=city, limit=8)
        args = with_budget(t, "search_restaurants", raw_args)
        try:
            validated = tool_registry.validate("search_restaurants", args)
        except PolicyViolation:
            t.deterministic = False
            return None
        s.last_query = pq.dish_query or pq.cuisine or pq.raw
        failed, data = await tool(t, "search_restaurants", validated)
        if failed:
            return (
                f"I couldn't check the catalogue right now because the search failed "
                f"({code_of(data).replace('_', ' ').lower()}). Please try again."
            )
        items = list(data.get("items") or [])
        was_fallback = False
        if not items and pq.dish_query:
            fb_args: dict[str, Any] = {"sort": "rating", "limit": 5}
            if city:
                fb_args["city"] = city
            if pq.vegetarian_only:
                fb_args["vegetarian_only"] = True
            fb_validated = tool_registry.validate("search_restaurants", with_budget(t, "search_restaurants", fb_args))
            fb_failed, fb_data = await tool(t, "search_restaurants", fb_validated)
            if not fb_failed:
                data, items, was_fallback = fb_data, list(fb_data.get("items") or []), True
        apply(t, "search_restaurants", False, data)
        return _render_search_reply(pq, items, int(data.get("total") or 0), was_fallback=was_fallback)

    return None


async def run_turn(t: Turn, history: list[dict[str, Any]], action: dict[str, Any] | None) -> str:
    s = t.state
    parsed = parse(t.message)
    s.hard = exclusions.merge(s.hard, parsed["hard"])
    s.soft.update(parsed["soft"])
    if _needs_cart_refresh(s, t.message, action):
        await refresh(t)
    if action:
        return await run_action(t, action)
    was_invalid = bool(t.notices)
    confirming = policy.is_first_confirmation(t.message) or policy.is_second_confirmation(t.message)
    if confirming and s.pending is None and s.last_order_id and not s.cart_items:
        failed, data = await tool(t, "track_order", {"order_id": s.last_order_id})
        apply(t, "track_order", failed, data)
        return "Nothing new was placed. " + " ".join(t.reports)
    if s.phase == "AWAITING_CONFIRMATION" and policy.is_first_confirmation(t.message):
        return await confirm(t, second=False)
    if s.phase == "AWAITING_SECOND_CONFIRMATION":
        if policy.is_second_confirmation(t.message):
            return await confirm(t, second=True)
        if policy.is_first_confirmation(t.message):
            return prompts.render_second(s.pending.total_paise if s.pending else 0)
    if was_invalid and s.cart_items and policy.is_first_confirmation(t.message):
        return "I haven't placed anything. " + (await make_preview(t) or "")
    if (det_reply := await try_deterministic(t)) is not None:
        return det_reply
    return await model_turn(t, history)

async def run_action(t: Turn, action: dict[str, Any]) -> str:
    """Buttons: the user's own click, executed directly. No model, no confirmation shortcut."""
    kind = action["type"]
    if kind == "preview":
        return await make_preview(t) or ""
    if kind == "menu":
        failed, data = await tool(t, "get_menu", {"restaurant_id": str(action["restaurant_id"])})
        if not failed:
            data = exclusions.screen(t.state.hard, t.lookup, "get_menu", data)
        apply(t, "get_menu", failed, data)
        return "Here's the menu." if not failed else f"I can't show that menu because {reason(code_of(data))}."
    if word := exclusions.blocked(t.state.hard, t.lookup, str(action["dish_id"])):
        return f"I didn't add that because {exclusions.why(word)}."
    failed, data = await tool(t, "add_to_cart", with_budget(t, "add_to_cart", {
        "dish_id": str(action["dish_id"]), "quantity": int(action.get("quantity") or 1)}))
    apply(t, "add_to_cart", failed, data)
    if failed:
        return f"I couldn't add that because {reason(code_of(data))}."
    return f"Added. Your cart total is {prompts.inr(data['total_paise'])} including fees and tax."
