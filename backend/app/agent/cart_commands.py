"""Remove or reduce cart lines from a chat message.

There is no MCP tool for this and the model has no part in it: the application reads a narrow set of
commands and calls the commerce service in the chat request's own transaction, so the change and the
stored reply commit together and a retried request cannot apply it twice."""
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlalchemy.orm import Session

from app.agent import orchestrator as o
from app.agent import prompts
from app.core.config import Settings
from app.models import User
from app.services import commerce as c

WORDS = {w: n for n, w in enumerate(
    "zero one two three four five six seven eight nine ten".split())}
NUMBER = rf"(?:\d{{1,2}}|{'|'.join(WORDS)})"
LEAD = r"^(?:please |pls )?"
TAIL = r"(?: please| pls)?[.!]*$"
REMOVE = re.compile(rf"{LEAD}(?:remove|delete)(?: the)? (.+?)(?: from (?:my |the )?cart)?{TAIL}", re.I)
SET = re.compile(rf"{LEAD}(?:make|set|change)(?: the)? (.+?)(?: quantity)?(?: to)? ({NUMBER}){TAIL}", re.I)
REDUCE = re.compile(rf"{LEAD}(?:reduce|decrease)(?: the)? (.+?)(?: quantity)?(?: (to|by) ({NUMBER}))?{TAIL}", re.I)
PRONOUNS = {"it", "that", "this", "them"}
EVERYTHING = {"everything", "all", "all items", "my cart", "the cart", "cart"}


@dataclass
class Command:
    kind: str           # remove | set | less
    name: str
    number: int = 1


def number(text: str) -> int:
    return WORDS[text.lower()] if text.lower() in WORDS else int(text)


def parse(message: str) -> Command | None:
    text = message.strip()
    if m := REMOVE.match(text):
        return Command("remove", m[1].casefold())
    if m := SET.match(text):
        return Command("set", m[1].casefold(), number(m[2]))
    if m := REDUCE.match(text):
        amount = number(m[3]) if m[3] else 1
        return Command("set" if (m[2] or "").lower() == "to" else "less", m[1].casefold(), amount)
    return None


def apply(session: Session, user: User, settings: Settings, t: o.Turn, command: Command,
          now: datetime) -> str | None:
    """The reply, or None when the message turns out not to be about the cart."""
    c.lock_user(session, user)
    lines = c.view_cart(session, user, settings)["items"]
    pronoun = command.name in PRONOUNS
    everything = command.kind == "remove" and command.name in EVERYTHING
    exact = [i for i in lines if i["name"].casefold() == command.name]
    found = lines if pronoun else exact or [i for i in lines if command.name in i["name"].casefold()]
    if not everything and not found:
        if command.kind != "remove" and not pronoun:
            return None  # e.g. "make dinner for 2"
        if pronoun:
            return "Your cart is empty. Which dish do you mean?"
        return "I couldn't find that in your cart, so nothing changed."
    if not everything and len(found) > 1:
        return f"Which one do you mean: {', '.join(prompts.clean(i['name']) for i in found)}? Nothing changed yet."
    try:
        if everything:
            c.clear_cart(session, user, now)
        else:
            line = found[0]
            quantity = {"remove": 0, "set": command.number, "less": line["quantity"] - command.number}[command.kind]
            if quantity > c.MAX_QUANTITY:
                return f"I can't set more than {c.MAX_QUANTITY} of one dish, so nothing changed."
            c.change_item(session, user, settings, now, line["item_id"], quantity if quantity > 0 else None,
                          t.state.hard.get("budget_paise"))
    except c.CommerceError as exc:
        return f"I couldn't change your cart because {o.reason(exc.code)}. Nothing changed."
    session.flush()
    cart: dict[str, Any] = jsonable_encoder(c.view_cart(session, user, settings))
    state = t.state
    state.cart_items, state.cart_version = len(cart["items"]), cart["version"]
    state.invalidate_pending()
    t.cards["cart"] = o.cart_card(cart)
    return f"Done. {prompts.render_cart(cart)}"
