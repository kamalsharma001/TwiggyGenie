"""Deterministic query preprocessing for Genie.

Extracts structured intents, dish/cuisine terms, filters, quantities, and contextual
references without invoking an external LLM or hardcoding individual dish names.
Shared by the deterministic router in orchestrator.py and DemoProvider.
"""
import re
from dataclasses import dataclass
from typing import Literal

Intent = Literal[
    "dish_search",
    "cuisine_search",
    "restaurant_search",
    "filter_shown",
    "select_cheapest",
    "add_from_shown",
    "view_cart",
    "preview_order",
    "track_order",
    "cancel_order",
    "ambiguous",
]

CUISINE_TERMS: tuple[tuple[str, str], ...] = (
    ("north indian", "North Indian"),
    ("south indian", "South Indian"),
    ("street food", "Street Food"),
    ("chinese", "Chinese"),
    ("seafood", "Seafood"),
    ("desserts", "Desserts"),
    ("dessert", "Desserts"),
    ("healthy", "Healthy"),
    ("italian", "Italian"),
    ("continental", "Continental"),
)

WORD_NUMS: dict[str, int] = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}

POSITION_WORDS: tuple[tuple[int, str], ...] = (
    (1, "first"), (2, "second"), (3, "third"), (4, "fourth"), (5, "fifth"),
)

STOP_WORDS = frozenset({
    "do", "does", "did", "we", "you", "they", "have", "has", "had", "got", "is", "are", "am", "was", "were",
    "there", "any", "some", "what", "which", "where", "when", "how", "much", "many", "if", "whether", "about",
    "tell", "check", "see", "look", "looking", "know", "could", "would", "should", "can", "may", "might",
    "pls", "please", "hey", "hi", "hello", "genie", "serve", "serving", "serves", "sell", "selling", "sells",
    "offer", "available", "availability", "stock", "right", "now", "today", "tonight", "currently", "here",
    "near", "nearby", "city", "this", "that", "menu", "price", "cost", "list", "items", "item", "dishes",
    "dish", "food", "meal", "meals", "options", "option", "restaurants", "restaurant", "place", "places",
    "spot", "spots", "suggest", "recommend", "recommendation", "recommendations", "something", "anything",
    "everything", "nothing", "eat", "eating", "drink", "craving", "want", "need", "like", "love", "order",
    "ordering", "get", "getting", "add", "adding", "find", "finding", "search", "show", "give", "pick",
    "select", "choose", "take", "buy", "with", "without", "and", "or", "but", "for", "from", "to", "of",
    "in", "at", "on", "by", "the", "a", "an", "my", "our", "your", "me", "us", "it", "them", "one", "two",
    "three", "four", "five", "veg", "vegetarian", "non", "nonveg", "jain", "eggetarian", "spicy", "mild",
    "budget", "friendly", "cheap", "cheapest", "lowest", "best", "top", "rated", "good", "fast", "faster",
    "fastest", "quick", "deliver", "delivering", "delivered", "delivery", "under", "below", "within", "max",
    "less", "than", "more", "cart", "only", "just",
})

# Signals that a request is open-ended, comparative, multi-part, or requires LLM reasoning.
AMBIGUOUS_PATTERN = re.compile(
    r"\b(compare|versus|vs\.?|difference|explain|why|should i|help me choose|"
    r"plan a|dinner for \d+|lunch for \d+|breakfast for \d+|meal for \d+|"
    r"party|group|combine|combo for|surprise me|mood|feel like|maybe|either|"
    r"except|instead|rather|swap|replace|anyway|insist|keep|a lot|message|"
    r"allergic|allergy|no\s+\w+|without\s+\w+|bina\s+\w+)\b",
    re.I,
)

# Clear dish-discovery / availability triggers for high-confidence deterministic search.
DISH_TRIGGER_PATTERN = re.compile(
    r"^\s*(?:do we have|do you have|have you got|got any|is .+ available|are .+ available|"
    r"find|search(?: for)?|show(?: me)?|order|get(?: me)?|i want|craving|looking for)\b",
    re.I,
)


def extract_cuisine(text: str) -> str | None:
    low = text.lower()
    for pattern, canonical in CUISINE_TERMS:
        if re.search(rf"\b{re.escape(pattern)}\b", low):
            return canonical
    return None


def extract_qty(text: str) -> int:
    if m := re.search(r"\b(\d{1,2})\b", text):
        val = int(m.group(1))
        if 1 <= val <= 20:
            return val
    for word, num in WORD_NUMS.items():
        if re.search(rf"\b{word}\b", text):
            return num
    return 1


def extract_price_paise(text: str) -> int | None:
    low = text.lower()
    if m := re.search(r"(?:under|below|max|upto|up to|less than)\s*₹?\s*(\d{2,5})", low):
        return int(m.group(1)) * 100
    return None


def extract_eta_minutes(text: str) -> int | None:
    low = text.lower()
    if m := re.search(r"(?:within|in|under)\s*(\d{1,3})\s*(?:min|mins|minutes)", low):
        return int(m.group(1))
    return None


def extract_query(text: str) -> str:
    cleaned = re.sub(r"under\s*₹?\s*\d{2,5}", " ", text.lower())
    cleaned = re.sub(r"(?:below|max|upto|up to|within|around|less than)\s*₹?\s*\d{2,5}", " ", cleaned)
    cleaned = re.sub(r"(?:within|in|under)\s*\d{1,3}\s*(?:min|mins|minutes)", " ", cleaned)
    for pattern, _ in CUISINE_TERMS:
        cleaned = re.sub(rf"\b{re.escape(pattern)}\b", " ", cleaned)
    cleaned = re.sub(r"[^a-z0-9\s]", " ", cleaned)
    words = [w for w in cleaned.split() if w not in STOP_WORDS and not w.isdigit()]
    return " ".join(words[:4])


def is_availability_question(text: str) -> bool:
    return bool(re.search(
        r"\b(do we have|do you have|have you got|got any|is .+ available|are .+ available|available\??)\b",
        text.lower(),
    ))


def dish_matches_query(dish_name: str, query: str) -> bool:
    if not query:
        return False
    hay = dish_name.casefold()
    hay_compact = hay.replace(" ", "")
    terms = query.casefold().split()
    return all(
        t in hay
        or (len(t) > 3 and t.endswith("s") and t[:-1] in hay)
        or (len(t) > 4 and t.endswith("ies") and (t[:-3] + "y") in hay)
        or (len(t) > 4 and t.endswith("es") and t[:-2] in hay)
        or (len(t) > 4 and t in hay_compact)
        for t in terms
    )


@dataclass(frozen=True)
class ParsedQuery:
    intent: Intent
    confidence: Literal["high", "low"]
    raw: str
    dish_query: str | None = None
    cuisine: str | None = None
    vegetarian_only: bool = False
    max_price_paise: int | None = None
    max_eta_minutes: int | None = None
    sort: Literal["rating", "eta", "price"] = "rating"
    quantity: int = 1
    position: int | None = None
    pronoun: bool = False
    wants_add: bool = False
    is_cheapest: bool = False
    availability_question: bool = False

    def search_args(self, city: str | None = None, limit: int = 8) -> dict[str, object]:
        args: dict[str, object] = {
            "vegetarian_only": self.vegetarian_only,
            "sort": self.sort,
            "limit": limit,
        }
        if self.cuisine:
            args["cuisine"] = self.cuisine
        if self.dish_query:
            args["query"] = self.dish_query
        if self.max_price_paise is not None:
            args["max_price_paise"] = self.max_price_paise
        if self.max_eta_minutes is not None:
            args["max_eta_minutes"] = self.max_eta_minutes
        if city:
            args["city"] = city
        return args


def analyze(message: str, *, has_shown_dishes: bool = False) -> ParsedQuery:
    """Deterministically classify a user message into a structured ParsedQuery."""
    text = " ".join(message.split())
    low = text.lower()

    cuisine = extract_cuisine(low)
    dish_query = extract_query(low) or None
    veg_only = bool(re.search(r"\bveg(etarian)?\b", low)) and "non" not in low
    max_price = extract_price_paise(low)
    max_eta = extract_eta_minutes(low)
    is_cheapest = "cheapest" in low or "lowest price" in low
    sort: Literal["rating", "eta", "price"] = (
        "eta" if max_eta is not None else ("price" if (is_cheapest or "budget" in low or "cheap" in low) else "rating")
    )
    qty = extract_qty(low)
    wants_add = bool(re.search(r"\b(add|get|pick|select|choose|take)\b", low))
    pronoun = bool(re.search(r"\b(it|that|this)\b", low))
    avail_q = is_availability_question(low)

    position: int | None = None
    for pos, word in POSITION_WORDS:
        if re.search(rf"\b{word}\b", low):
            position = pos
            break
    if position is None and (m := re.search(r"\boption\s*(\d)\b", low)):
        val = int(m.group(1))
        if 1 <= val <= 5:
            position = val

    # Preview / view cart / cancel are always straightforward intents when phrased cleanly.
    if re.search(r"\b(preview|proceed to checkout|checkout)\b", low) and not AMBIGUOUS_PATTERN.search(low):
        return ParsedQuery(
            intent="preview_order", confidence="high", raw=text,
            max_price_paise=max_price,
        )
    if re.search(r"\b(view|show|check|what(?:'s| is) in)\b.*\bcart\b", low) or low in ("cart", "my cart"):
        return ParsedQuery(intent="view_cart", confidence="high", raw=text)

    # Open-ended, comparative, or constraint-heavy messages go to the LLM (low confidence).
    if AMBIGUOUS_PATTERN.search(low):
        return ParsedQuery(
            intent="ambiguous", confidence="low", raw=text,
            dish_query=dish_query, cuisine=cuisine, vegetarian_only=veg_only,
            max_price_paise=max_price, max_eta_minutes=max_eta, sort=sort,
            quantity=qty, availability_question=avail_q,
        )

    # Follow-up selection against already shown dishes.
    if has_shown_dishes and is_cheapest:
        return ParsedQuery(
            intent="add_from_shown" if wants_add else "select_cheapest",
            confidence="high", raw=text, quantity=qty, wants_add=wants_add, is_cheapest=True,
        )
    if has_shown_dishes and wants_add and (position is not None or pronoun or dish_query):
        return ParsedQuery(
            intent="add_from_shown", confidence="high", raw=text,
            dish_query=dish_query, quantity=qty, position=position, pronoun=pronoun, wants_add=True,
        )
    if has_shown_dishes and max_price is not None and not dish_query and not cuisine and not veg_only:
        if re.search(r"\b(only|filter|cheaper|from those|from these|under)\b", low):
            return ParsedQuery(
                intent="filter_shown", confidence="high", raw=text,
                max_price_paise=max_price, sort="price",
            )

    # Do not turn cart-edit/add commands without shown results into catalogue searches.
    if wants_add or re.search(r"\bclear\b", low):
        return ParsedQuery(
            intent="ambiguous", confidence="low", raw=text,
            dish_query=dish_query, cuisine=cuisine, vegetarian_only=veg_only,
            max_price_paise=max_price, max_eta_minutes=max_eta, sort=sort,
            quantity=qty, availability_question=avail_q,
        )

    # Clear single-purpose catalogue searches.
    if dish_query:
        words = text.split()
        explicit_dish_ask = bool(DISH_TRIGGER_PATTERN.search(low)) or (
            len(words) <= 3 and not re.search(r"^\s*(hi|hello|hey|ok|okay|yes|no|thanks|add)\b", low)
        )
        if explicit_dish_ask:
            return ParsedQuery(
                intent="dish_search", confidence="high", raw=text,
                dish_query=dish_query, cuisine=cuisine, vegetarian_only=veg_only,
                max_price_paise=max_price, max_eta_minutes=max_eta, sort=sort,
                availability_question=avail_q,
            )
        return ParsedQuery(
            intent="ambiguous", confidence="low", raw=text,
            dish_query=dish_query, cuisine=cuisine, vegetarian_only=veg_only,
            max_price_paise=max_price, max_eta_minutes=max_eta, sort=sort,
            availability_question=avail_q,
        )
    if cuisine:
        return ParsedQuery(
            intent="cuisine_search", confidence="high", raw=text,
            cuisine=cuisine, vegetarian_only=veg_only,
            max_price_paise=max_price, max_eta_minutes=max_eta, sort=sort,
        )
    if veg_only or max_price is not None or max_eta is not None or re.search(
        r"\b(best[- ]rated|restaurants?|budget|cheap|cheapest|spicy)\b", low
    ):
        return ParsedQuery(
            intent="restaurant_search", confidence="high", raw=text,
            vegetarian_only=veg_only, max_price_paise=max_price,
            max_eta_minutes=max_eta, sort=sort,
        )

    return ParsedQuery(intent="ambiguous", confidence="low", raw=text)
