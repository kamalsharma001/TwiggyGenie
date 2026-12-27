"""Deterministic gates. Nothing here asks a model. Confirmation is recognised from the user's own
message with an allowlist of words, so any extra content (an item, a question, a doubt) is not consent."""
import re
from typing import Any

from app.agent.exceptions import PolicyViolation

MODEL_TOOLS = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "track_order",
               "cancel_order"}
FORBIDDEN_ARGS = {"user_id", "confirmation_id", "approval_id", "preview_id", "token", "authorization"}
COMMON = {"yes", "yeah", "yep", "yup", "haan", "haa", "han", "ha", "ok", "okay", "sure", "please", "pls", "the",
          "my", "this", "and", "now", "bhai", "ji", "thanks", "thank", "you", "abhi", "jaldi", "it"}
ACTIONS = {"place", "confirm", "order", "proceed", "ahead", "kar", "kardo", "karo", "kr"}
FIRST = COMMON | ACTIONS | {"go", "do"}
SECOND = COMMON | {"i", "approve", "approved", "authorize", "authorise", "manzoor", "place", "order", "it", "go",
                   "ahead"}
AFFIRM = {"yes", "yeah", "yep", "yup", "haan", "haa", "han", "ha"}
KAR = {"kar", "kardo", "karo", "kr"}
APPROVAL_WORDS = {"approve", "approved", "authorize", "authorise", "manzoor"}

def words(message: str) -> list[str]:
    return re.findall(r"[a-z]+", message.lower().replace("'", "").replace("\u2019", ""))

# Consent and cancellation are read only from plain Latin text. Anything else (another script, an emoji,
# a number) could negate or change the request, and the word list would not see it.
PLAIN = re.compile(r"[A-Za-z\s.,!'\u2019\u2026-]*")

def is_first_confirmation(message: str) -> bool:
    w = set(words(message))
    if not PLAIN.fullmatch(message) or not w or not w <= FIRST:
        return False
    affirmed = bool(w & AFFIRM)
    return (bool(w & {"confirm", "proceed"}) or {"go", "ahead"} <= w
            or ("place" in w and bool(w & {"order", "it"}))
            or (bool(w & KAR) and (affirmed or bool(w & {"order", "place"})))
            or (affirmed and "order" in w and bool(w & {"it", "this"})))

def is_second_confirmation(message: str) -> bool:
    w = set(words(message))
    return bool(PLAIN.fullmatch(message)) and w <= SECOND and bool(w & APPROVAL_WORDS)

ORDER_REF = re.compile(r"\b(?=[0-9a-f-]*\d)[0-9a-f]{8}(?:-[0-9a-f]{4}){0,3}(?:-[0-9a-f]{12})?\b", re.I)
CANCEL_WORDS = COMMON | {
    "cancel", "radd", "order", "that", "last", "previous", "recent", "latest", "placed", "just", "i", "want", "wanna",
    "to", "would", "like", "id", "need", "can", "could", "will", "kar", "karo", "kardo", "karna", "hai", "do", "de",
    "dijiye", "mujhe", "mera", "meri", "wala", "food", "delivery", "me", "for", "immediately", "right", "away", "go",
    "ahead"}

def is_cancel_request(message: str) -> bool:
    """A direct instruction or polite request to cancel. Negated, hypothetical, conditional or mixed
    messages contain words outside the list and are refused."""
    text = ORDER_REF.sub(" ", message)
    polite = text.rstrip().endswith("?")
    body = text.rstrip().rstrip("?")
    w = words(body)
    if not PLAIN.fullmatch(body) or not {"cancel", "radd"} & set(w) or not set(w) <= CANCEL_WORDS:
        return False
    for this, after in zip(w, [*w[1:], ""], strict=True):  # "can you", never "can I" or "I will"
        if this in ("can", "could", "will") and after != "you":
            return False
        if this == "would" and after not in ("you", "like"):
            return False
    return not polite or bool({"can", "could", "will", "would"} & set(w))

def names_earlier_order(message: str) -> bool:
    return bool({"last", "previous", "placed"} & set(words(message)))

def stated_budgets(message: str) -> set[int]:
    """Amounts (paise) the user actually wrote in this message."""
    t = message.lower().replace(",", "")
    found: set[int] = set()
    for pattern in (r"(?:₹|rs\.?|inr)\s*(\d{1,7})", r"(?:under|below|within|budget(?: of)?|upto|up to|max(?:imum)?"
                    r"|less than)\s*(?:₹|rs\.?|inr)?\s*(\d{1,7})(?!\d|\s*(?:min|km))",
                    r"(\d{1,7})\s*(?:rupees|rs\b|tak\b|ke andar|se kam)"):
        found.update(int(m) * 100 for m in re.findall(pattern, t))
    return found

REPLACE = re.compile(r"\b(replace|clear|empty|start over|new cart|discard|switch|different restaurant|"
                     r"another restaurant|change (the )?restaurant|naya cart)\b", re.I)
CANCEL = re.compile(r"\b(cancel|radd)\b", re.I)

def check_tool_call(name: str, args: Any, known_orders: list[str], message: str) -> None:
    if name == "place_order":
        raise PolicyViolation("place_order is not available to the model; the application places orders")
    if name not in MODEL_TOOLS:
        raise PolicyViolation(f"unknown tool {name[:40]!r}")
    if not isinstance(args, dict):
        raise PolicyViolation("arguments must be an object")
    if bad := FORBIDDEN_ARGS & set(args):
        raise PolicyViolation(f"argument not allowed: {sorted(bad)[0]}")
    if args.get("replace_cart") and not REPLACE.search(message):
        raise PolicyViolation("replace_cart needs the user to ask to replace or clear the cart")
    if args.get("max_total_paise") is not None and args["max_total_paise"] not in stated_budgets(message):
        raise PolicyViolation("max_total_paise must be an amount the user stated in this message")
    if name == "cancel_order":
        if not is_cancel_request(message):
            raise PolicyViolation("cancel_order needs a clear request to cancel, with no condition or doubt")
        if str(args.get("order_id")) not in known_orders:
            raise PolicyViolation("unknown order for this conversation")

# Words a model could use to report an order outcome. Outcomes are only ever rendered by the application
# from backend results, so model text containing them is replaced. A regex cannot catch every paraphrase.
ORDER_CLAIM = re.compile(
    r"\b(placed|booked|cancell?ed|delivered|refunded|dispatched)\b"
    r"|\bout for delivery\b|\bon (its|it's|the) way\b|\bbeing (prepared|cooked|delivered)\b"
    r"|\b(order|food|delivery)\b.{0,40}\b(confirmed|accepted|preparing|arriving|will arrive|will reach)\b"
    r"|\b(confirmed|accepted)\b.{0,40}\border\b"
    r"|\b(order|cancel|deliver\w*)\b.{0,20}\b(ho ?gaya|ho ?gayi|ho chuka|kar diya|kar di)\b",
    re.I | re.S)
ORDER_QUESTION = re.compile(
    r"\btrack\b|\border status\b|\bstatus of\b|\bwhere('s| is) my (order|food)\b"
    r"|\b(is|was|has) my (order|food)\b|\bdid (you|my order)\b.{0,30}\b(place|cancel|order|go through)"
    r"|\bcancel\b.{0,20}\border\b|\bmera (order|khana)\b", re.I)

CART_CLAIM = re.compile(
    r"\b(i|we)('ve|\u2019ve| have| just| have just)? (added|removed|updated|cleared|replaced|changed|put)\b"
    r"|\b(has|have|was|were|is|are)( now| been)+ (added|removed|updated|cleared|replaced)\b"
    r"|^\W*(added|removed)\b"
    r"|\b(added|removed)\b.{0,60}\b(cart|basket)\b"
    r"|\b(cart|basket)\b.{0,30}\b(now (has|contains)|updated|cleared)\b"
    r"|\b(cart|basket) (mein|me)\b.{0,30}\b(add|daal)( kar)? (diya|di)\b"
    r"|कार्ट.{0,40}(जोड़ दिया|डाल दिया)", re.I)
MORE_ORDER_CLAIM = re.compile(
    r"\b(order|food|meal|delivery|rider)\b.{0,40}\b(coming|en route|heading|reach(es|ing)? you|picked up)\b"
    r"|\b(heading|coming) your way\b|\bwill (reach|be with) you\b"
    r"|ऑर्डर.{0,40}(हो गया|कर दिया|रद्द|पहुंच)", re.I)
NOTHING_CHANGED = "I haven't placed, cancelled or changed anything in your cart or orders with this reply."
ADD_ASK = re.compile(r"^\W*(please |pls )?(add|put)\b|\b(add|daal)( kar)? ?(do|dijiye)\b", re.I)
PLACE_ASK = re.compile(r"\b(place|confirm)\b.{0,20}\border\b|\border (place )?(kar ?do|karo)\b", re.I)

def check_reply(text: str) -> tuple[str, bool]:
    """Model text for a turn in which nothing was changed. Drops the sentences that report an outcome.
    Returns (text, whether a cart claim was dropped). Word patterns: paraphrases can get through."""
    kept, order, cart = [], False, False
    for sentence in re.split(r"(?<=[.!?\u0964])\s+|\n+", text):
        is_order = bool(ORDER_CLAIM.search(sentence) or MORE_ORDER_CLAIM.search(sentence))
        is_cart = bool(CART_CLAIM.search(sentence))
        order, cart = order or is_order, cart or is_cart
        if not (is_order or is_cart):
            kept.append(sentence)
    if not (order or cart):
        return text, False
    hint = ["Ask me to track your order and I'll show its recorded status."] if order else []
    return " ".join([NOTHING_CHANGED, *kept, *hint]), cart
