"""Constraints stated in the chat ("no dairy", "I'm allergic to soy") but not saved in the profile.

The backend enforces the saved profile. These are enforced here, by the application, so they never depend
on the model remembering them. A constraint only ever narrows what is allowed."""
import re
from collections.abc import Callable
from typing import Any

from app.auth.schemas import normalize_label
from app.services.commerce import canonical

Lookup = Callable[[str], tuple[str, list[str] | None] | None]  # dish id -> (name, allergens)


def merge(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """Exclusions and allergies accumulate for the conversation; later messages cannot drop them."""
    merged = {**old, **new}
    for key in ("exclusions", "allergies"):
        if values := sorted({*old.get(key, []), *new.get(key, [])}):
            merged[key] = values
    return merged


def violation(hard: dict[str, Any], name: str, allergens: list[str] | None) -> str | None:
    """The stated word this dish breaks, or None."""
    found = canonical(allergens)[0] if allergens is not None else None
    for stated, is_allergy in [*((a, True) for a in hard.get("allergies", [])),
                               *((e, False) for e in hard.get("exclusions", []))]:
        mapped = normalize_label(stated)
        if mapped:
            if found is None or found & set(mapped):
                return stated
        elif is_allergy:
            return stated  # an allergy that cannot be checked against menus blocks, like the backend does
        elif re.search(rf"\b{re.escape(stated.rstrip('s'))}s?\b", name.casefold()):
            return stated
    return None


def blocked(hard: dict[str, Any], lookup: Lookup, dish_id: str) -> str | None:
    if not (hard.get("allergies") or hard.get("exclusions")):
        return None
    dish = lookup(dish_id)
    return violation(hard, *dish) if dish else None  # unknown id: the backend rejects it


def why(word: str) -> str:
    return f"you asked me to avoid {word.replace('_', ' ')} and I can't treat this dish as safe for that"


def screen(hard: dict[str, Any], lookup: Lookup, tool: str, data: dict[str, Any]) -> dict[str, Any]:
    """Apply stated constraints to search and menu results before the model or the user sees them."""
    if tool == "get_menu":
        dishes = [d if not d.get("eligible") or not blocked(hard, lookup, d["id"])
                  else {**d, "eligible": False, "block_reason": "STATED_EXCLUSION"} for d in data.get("dishes", [])]
        return {**data, "dishes": dishes}
    if tool == "search_restaurants":
        items = []
        for r in data.get("items", []):
            if "matching_dishes" in r:
                keep = [d for d in r["matching_dishes"] if not blocked(hard, lookup, d["id"])]
                if not keep:
                    continue
                r = {**r, "matching_dishes": keep}
            items.append(r)
        removed = len(data.get("items", [])) - len(items)
        return {**data, "items": items, "total": data.get("total", 0) - removed}
    return data
