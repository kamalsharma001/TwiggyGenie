"""Light, deterministic extraction of constraints from one user message (English and common Hinglish).
Results are hints for the model and for logs. The saved profile stays authoritative."""
import re
from typing import Any

from app.agent.policy import stated_budgets
from app.auth.schemas import normalize_label

CUISINES = ["north indian", "south indian", "chinese", "italian", "continental", "biryani", "burger", "dessert"]

NOT_ALLERGENS = {"nothing", "anything", "any", "no", "a", "an", "the", "my", "food", "have", "some", "i"}

def parse(message: str) -> dict[str, Any]:
    t = " ".join(message.lower().split())
    hard: dict[str, Any] = {}
    soft: dict[str, Any] = {}
    if budgets := stated_budgets(message):
        hard["budget_paise"] = min(budgets)
    if "jain" in t:
        hard["requested_diet"] = "jain"
    elif re.search(r"\bnon[- ]?veg\b|\bchicken\b|\bmutton\b|\bfish\b|\bprawn", t) and not re.search(
            r"\b(no|without|bina)\s+(chicken|mutton|fish)|(chicken|mutton|fish)\s+nahi", t):
        hard["requested_diet"] = "nonveg"
    elif re.search(r"\beggetarian\b", t):
        hard["requested_diet"] = "eggetarian"
    elif re.search(r"\bveg(etarian)?\b|\bshakahari\b", t):
        hard["requested_diet"] = "veg"
    exclusions: list[str] = []
    for m in re.findall(r"\b(?:no|without|bina|avoid)\s+([a-z]+(?: [a-z]+)?)", t) + re.findall(
            r"\b([a-z]+)\s+nahi\s+chahiye", t):
        first = m.split()[0]
        mapped = normalize_label(m) or normalize_label(first)
        exclusions.extend(mapped or [first])
    allergies: list[str] = []
    for m in re.findall(r"\ballerg(?:ic|y) to ([a-z_ ,&]+)", t) + re.findall(r"\b([a-z]+) allerg(?:y|ies)\b", t):
        for part in re.split(r",|&|\band\b", m):
            words = part.split()
            if not words or words[0] in NOT_ALLERGENS:
                continue
            pair = " ".join(words[:2])
            allergies.extend(normalize_label(pair) or normalize_label(words[0]) or [words[0]])
    if allergies:
        hard["allergies"] = sorted(set(allergies))
    if exclusions:
        hard["exclusions"] = sorted(set(exclusions))
    if re.search(r"\b(kam mirchi|less spicy|not (too )?spicy|mild|bina mirchi)\b", t):
        soft["spice"] = "low"
    elif re.search(r"\b(spicy|teekha|tikha|zyada mirchi)\b", t):
        soft["spice"] = "high"
    if re.search(r"\b(cheaper|sasta|kuch sasta)\b", t):
        soft["price"] = "cheaper"
    if cuisines := [c for c in CUISINES if c in t]:
        soft["cuisines"] = cuisines
    if m := re.search(r"(?:in|within|under)\s+(\d{1,3})\s*(?:min|mins|minutes)"
                      r"|(\d{1,3})\s*(?:min|minutes)\s*(?:mein|me)", t):
        soft["max_eta_minutes"] = int(m.group(1) or m.group(2))
    if m := re.search(r"\b(breakfast|lunch|dinner|snack)\b", t):
        soft["meal"] = m.group(1)
    return {"hard": hard, "soft": soft}
