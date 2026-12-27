"""Deterministic Smart Meal Composer service.

The LLM may explain or recommend wording; this module is the sole authority for
dietary/vegan/Jain/allergen enforcement, restaurant/dish availability, pricing,
budget compliance, and atomic idempotent cart additions.

Dataset descriptions are treated as untrusted text and are never read as instructions.
Official catalogue records have no verified serving sizes, so suggested quantities
are explicitly labelled as unverified estimates."""
import math
import re
import uuid
from datetime import datetime
from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agent.policy import stated_budgets
from app.auth.schemas import normalize_label
from app.core.config import Settings
from app.models import Dish, IdempotencyKey, Restaurant, User, UserProfile
from app.services import commerce as c
from app.services.commerce import CommerceError
from app.services.idempotency import find, fingerprint
from app.services.ids import in_mode, public_id, resolve

MAX_PEOPLE = 12
WORD_NUMBERS = {
    "one": 1, "solo": 1, "myself": 1, "me": 1, "single": 1,
    "two": 2, "couple": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}
KNOWN_CUISINES = [
    "north indian", "south indian", "chinese", "biryani", "street food",
    "healthy", "seafood", "desserts", "dessert", "italian", "continental",
]
CUISINE_CANON = {"dessert": "desserts"}
STOP_EXCLUSIONS = {"the", "a", "an", "my", "this", "that", "it", "meal", "order", "dish", "items"}
VEGAN_FORBIDDEN_ALLERGENS = {"dairy", "milk", "lactose", "paneer", "ghee", "whey", "curd", "egg", "eggs", "honey"}
VEGAN_FORBIDDEN_NAME = re.compile(
    r"\b(paneer|cheese|butter|ghee|cream|curd|yogurt|raita|lassi|milk|malai|custard|jamun|brownie|egg|chicken|mutton|fish|prawn|crab|honey)\b",
    re.I,
)
DESSERT_RE = re.compile(r"\b(gulab|jamun|rasmalai|brownie|custard|chikki|sweet|dessert|halwa|kheer|cake)\b", re.I)
SIDE_RE = re.compile(r"\b(rice|paratha|naan|roti|bhature|pav|idli|vada|upma|bread)\b", re.I)
SALAD_RE = re.compile(r"\b(salad|sprouts|chaat|pani puri|bhel puri|dabeli|fruit)\b", re.I)


def dish_role(name: str, cuisine: str | None) -> str:
    if DESSERT_RE.search(name) or (cuisine or "").lower() == "desserts":
        return "dessert"
    if SALAD_RE.search(name):
        return "starter"
    if SIDE_RE.search(name) and not re.search(r"\b(biryani|fried rice|pav bhaji|vada pav)\b", name, re.I):
        return "side"
    return "main"


def _strip_variant(name: str) -> str:
    return re.sub(r"\s*\((regular|large|combo|special)\)\s*$", "", name.strip(), flags=re.I).lower()


def _normalize_allergen_list(values: list[str]) -> list[str]:
    out: set[str] = set()
    for raw in values:
        cleaned = " ".join(str(raw).split()).casefold()
        if not cleaned:
            continue
        mapped = normalize_label(cleaned)
        out.update(mapped if mapped is not None else [cleaned])
    return sorted(out)


def _stricter_diet(a: str, b: str) -> str:
    rank = {"nonveg": 0, "eggetarian": 1, "veg": 2, "vegan": 3, "jain": 4}
    # If both vegan and jain are requested, handle via explicit vegan flag + jain diet.
    return a if rank.get(a, 0) >= rank.get(b, 0) else b


def parse_people(text: str) -> int | None:
    t = text.lower()
    if m := re.search(r"\bfor\s+(\d{1,2})\s*(?:people|persons|pax|guests|adults|friends)?\b", t):
        return max(1, min(MAX_PEOPLE, int(m.group(1))))
    if m := re.search(r"\b(\d{1,2})\s*(?:people|persons|pax|guests|adults|friends)\b", t):
        return max(1, min(MAX_PEOPLE, int(m.group(1))))
    if m := re.search(r"\bfor\s+(one|two|three|four|five|six|seven|eight|nine|ten|myself|me|solo|a couple)\b", t):
        word = m.group(1).replace("a ", "")
        return WORD_NUMBERS.get(word)
    if m := re.search(r"\b(one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:people|persons|pax|guests)\b", t):
        return WORD_NUMBERS.get(m.group(1))
    if re.search(r"\bsolo\b", t):
        return 1
    return None


def parse_meal_request(message: str) -> dict[str, Any]:
    """Parse structured meal hints from natural language (English / common Hinglish)."""
    t = " ".join(message.lower().split())
    parsed: dict[str, Any] = {}

    if (people := parse_people(t)) is not None:
        parsed["people"] = people

    if m := re.search(r"\b(breakfast|lunch|dinner|snacks?)\b", t):
        parsed["meal_type"] = "snacks" if m.group(1).startswith("snack") else m.group(1)

    if "vegan" in t:
        parsed["vegan"] = True
        parsed["diet"] = "veg"
    if re.search(r"\bjain\b", t):
        parsed["diet"] = "jain"
    elif re.search(r"\bnon[- ]?veg(?:etarian)?\b", t) and not re.search(r"\bno\s+non[- ]?veg\b", t):
        parsed["diet"] = "nonveg"
    elif re.search(r"\beggetarian\b", t):
        parsed["diet"] = "eggetarian"
    elif re.search(r"\bveg(?:etarian)?\b|\bshakahari\b", t) and "vegan" not in t:
        parsed["diet"] = "veg"

    # Allergens & exclusions stated in natural language
    allergens: list[str] = []
    exclusions: list[str] = []
    for m in re.findall(r"\b(?:no|without|avoid|skip|remove|drop|bina)\s+([a-z]+(?:\s+[a-z]+)?)", t):
        words = m.split()
        first = words[0]
        if first in STOP_EXCLUSIONS:
            if len(words) > 1 and words[1] not in STOP_EXCLUSIONS:
                first = words[1]
            else:
                continue
        if first in {"onion", "garlic", "rice", "paneer", "mushroom", "spicy", "dessert", "sweets", "sweet"}:
            exclusions.append(first.rstrip("s") if first == "sweets" else first)
            continue
        mapped = normalize_label(m) or normalize_label(first)
        if mapped:
            allergens.extend(mapped)
        elif re.search(r"allerg", t):
            allergens.append(first)
        else:
            exclusions.append(first)

    for m in re.findall(r"\ballerg(?:ic|y)\s+to\s+([a-z_ ,&]+)", t):
        for part in re.split(r",|&|\band\b", m):
            words = part.split()
            if not words or words[0] in STOP_EXCLUSIONS:
                continue
            pair = " ".join(words[:2])
            mapped = normalize_label(pair) or normalize_label(words[0])
            allergens.extend(mapped or [words[0]])

    if allergens:
        parsed["allergens"] = _normalize_allergen_list(allergens)
    if exclusions:
        parsed["exclusions"] = sorted(set(exclusions))

    if budgets := stated_budgets(message):
        parsed["budget_paise"] = min(budgets)

    for c_name in KNOWN_CUISINES:
        if c_name in t:
            canon = CUISINE_CANON.get(c_name, c_name)
            parsed["cuisine"] = canon.title()
            break

    if re.search(r"\b(cheaper|less expensive|lower price|budget[- ]friendly|sasta)\b", t):
        parsed["cheaper"] = True
    if re.search(r"\b(add|include|with)\s+(?:a\s+)?(dessert|sweet|gulab|brownie|rasmalai|custard)\b", t):
        parsed["want_dessert"] = True
    if m := re.search(r"\breplace\s+(?:the\s+)?([a-z][a-z ]{1,30}?)(?:\s+dish|\s+item)?$", t):
        parsed["replace_target"] = m.group(1).strip()
    elif m := re.search(r"\breplace\s+(?:the\s+)?([a-z][a-z ]{1,30}?)(?:\s+with\s+|\s+for\s+|$)", t):
        parsed["replace_target"] = m.group(1).strip()

    if m := re.search(r"\badd\s+(?:a\s+|an\s+|one\s+)?([a-z][a-z ]{1,30})$", t):
        parsed["add_target"] = m.group(1).strip()

    if m := re.search(r"\bremove\s+(?:the\s+)?([a-z][a-z ]{1,30})$", t):
        parsed["remove_target"] = m.group(1).strip()

    return parsed


def is_dish_safe(
    dish: Dish,
    profile: UserProfile,
    settings: Settings,
    effective_diet: str,
    effective_allergens: list[str],
    vegan: bool,
    exclusions: list[str],
) -> str | None:
    """Authoritative safety gate combining profile + meal request constraints."""
    if not dish.is_available:
        return "DISH_UNAVAILABLE"

    # Temporary profile view (never persisted) with strictest diet & union of allergens
    temp_profile = UserProfile(
        diet=effective_diet,
        allergens=effective_allergens,
        city=profile.city,
        default_budget_paise=profile.default_budget_paise,
    )
    if reason := c.block_reason(dish, temp_profile, settings):
        return reason

    if vegan:
        if dish.diet != "veg":
            return "VEGAN_CONFLICT"
        if settings.allergen_strict_mode and dish.allergens is None:
            return "ALLERGEN_INFORMATION_INCOMPLETE"
        if dish.allergens is not None:
            known, _ = c.canonical(dish.allergens)
            if known & VEGAN_FORBIDDEN_ALLERGENS:
                return "VEGAN_CONFLICT"
        if VEGAN_FORBIDDEN_NAME.search(dish.name):
            return "VEGAN_CONFLICT"

    name_lower = dish.name.casefold()
    for term in exclusions:
        if term and term.casefold() in name_lower:
            return "EXCLUDED_BY_REQUEST"

    return None


def _item_dict(d: Dish, r: Restaurant, quantity: int) -> dict[str, Any]:
    return {
        "dish_id": public_id(d),
        "name": d.name,
        "quantity": quantity,
        "unit_price_paise": d.price_paise,
        "line_total_paise": d.price_paise * quantity,
        "diet": d.diet,
        "jain_friendly": d.jain_friendly,
        "allergens": d.allergens,
        "prep_minutes": d.prep_minutes,
        "role": dish_role(d.name, r.cuisine),
        "cuisine": r.cuisine,
        "serving_info": "unverified",
    }


def _build_combo_for_restaurant(
    r: Restaurant,
    eligible: list[Dish],
    people: int,
    budget_paise: int | None,
    settings: Settings,
    cheaper: bool,
    want_dessert: bool,
) -> dict[str, Any] | None:
    """Pick a balanced, deduplicated single-restaurant meal inside the budget cap."""
    sorter = (lambda d: (d.price_paise, d.name)) if cheaper else (lambda d: (d.price_paise, -float(d.rating or 0)))
    mains = sorted([d for d in eligible if dish_role(d.name, r.cuisine) == "main"], key=sorter)
    sides = sorted([d for d in eligible if dish_role(d.name, r.cuisine) == "side"], key=sorter)
    starters = sorted([d for d in eligible if dish_role(d.name, r.cuisine) == "starter"], key=sorter)
    desserts = sorted([d for d in eligible if dish_role(d.name, r.cuisine) == "dessert"], key=sorter)

    # Deduplicate by normalized base name so we avoid picking both "Dal Makhani" and "Dal Makhani (Large)"
    def unique_by_base(items: list[Dish]) -> list[Dish]:
        seen: set[str] = set()
        out: list[Dish] = []
        for d in items:
            base = _strip_variant(d.name)
            if base not in seen:
                seen.add(base)
                out.append(d)
        return out

    mains = unique_by_base(mains)
    sides = unique_by_base(sides)
    starters = unique_by_base(starters)
    desserts = unique_by_base(desserts)

    chosen: list[tuple[Dish, int]] = []
    used_ids: set[uuid.UUID] = set()

    def current_total(lines: list[tuple[Dish, int]]) -> int:
        return c.price([(d.price_paise, q) for d, q in lines], settings)["total_paise"]

    def fits(lines: list[tuple[Dish, int]]) -> bool:
        return budget_paise is None or current_total(lines) <= budget_paise

    # Start with distinct mains (at least 1; scale with people where variety & budget permit).
    target_mains = min(len(mains), max(1, min(3, math.ceil(people / 2) if people > 1 else 1)))
    if not mains:
        fallback_pool = unique_by_base(sorted(eligible, key=sorter))
        if not fallback_pool:
            return None
        first = fallback_pool[0]
        if not fits([(first, 1)]):
            return None
        chosen.append((first, 1))
        used_ids.add(first.id)
    else:
        for d in mains:
            if len(chosen) >= target_mains:
                break
            candidate = [*chosen, (d, 1)]
            if fits(candidate):
                chosen = candidate
                used_ids.add(d.id)
        if not chosen:
            return None

    # Add a complementary side/bread/rice if available and fits budget.
    for d in sides:
        if d.id in used_ids:
            continue
        candidate = [*chosen, (d, 1)]
        if fits(candidate):
            chosen = candidate
            used_ids.add(d.id)
            break

    # Add starter/salad for variety on larger meals or when available.
    if people >= 2 and starters:
        for d in starters:
            if d.id in used_ids:
                continue
            candidate = [*chosen, (d, 1)]
            if fits(candidate):
                chosen = candidate
                used_ids.add(d.id)
                break

    # Add dessert when explicitly requested (or as a nice touch for larger budgets).
    if desserts and (want_dessert or (budget_paise is None or current_total(chosen) * 1.25 <= budget_paise)):
        for d in desserts:
            if d.id in used_ids:
                continue
            candidate = [*chosen, (d, 1)]
            if fits(candidate):
                chosen = candidate
                used_ids.add(d.id)
                break

    # If the user asked for multiple people and we have fewer total item units than people,
    # scale quantities conservatively while staying strictly within budget.
    if people > 1 and not cheaper:
        total_qty = sum(q for _, q in chosen)
        idx = 0
        while total_qty < people and idx < 6:
            pos = idx % len(chosen)
            d, q = chosen[pos]
            if q >= c.MAX_QUANTITY:
                break
            trial = [*chosen]
            trial[pos] = (d, q + 1)
            if not fits(trial):
                break
            chosen = trial
            total_qty += 1
            idx += 1

    amounts = c.price([(d.price_paise, q) for d, q in chosen], settings)
    if budget_paise is not None and amounts["total_paise"] > budget_paise:
        return None

    roles_present = sorted({dish_role(d.name, r.cuisine) for d, _ in chosen})
    return {
        "restaurant_id": public_id(r),
        "restaurant_name": r.name,
        "city": r.city,
        "cuisine": r.cuisine,
        "rating": str(r.rating) if r.rating is not None else None,
        "price_band": r.price_band,
        "is_open": bool(r.is_open),
        "items": [_item_dict(d, r, q) for d, q in chosen],
        "pricing": amounts,
        "roles": roles_present,
        "people": people,
        "serving_info": "unverified",
        "quantity_note": (
            "Suggested quantities based on group size; official catalogue does not include verified serving sizes."
        ),
        "requires_high_value_approval": amounts["total_paise"] > c.HIGH_VALUE_PAISE,
    }


def _default_explanation(proposal: dict[str, Any], constraints: dict[str, Any]) -> str:
    items_desc = ", ".join(f"{i['quantity']}x {i['name']}" for i in proposal["items"])
    total_rs = proposal["pricing"]["total_paise"] / 100
    parts = [
        (
            f"I put together a {constraints['meal_type'] or 'meal'} for {proposal['people']} "
            f"from {proposal['restaurant_name']} ({proposal['cuisine']}): {items_desc}."
        ),
        f"Estimated total is ₹{total_rs:,.2f} (including delivery, packaging, and tax).",
    ]
    if constraints.get("budget_paise"):
        parts.append(f"This stays within your ₹{constraints['budget_paise'] / 100:,.0f} budget.")
    if constraints.get("vegan"):
        parts.append("Filtered to vegetarian dishes with no dairy, egg, honey, or animal ingredients listed.")
    elif constraints.get("diet"):
        parts.append(f"All items meet your {constraints['diet']} dietary rule.")
    if constraints.get("allergens"):
        parts.append(f"Excluded allergens: {', '.join(constraints['allergens'])}.")
    parts.append("Suggested quantities are estimates because serving sizes are not verified in the dataset.")
    return " ".join(parts)


def compose_meal(
    session: Session,
    user: User,
    settings: Settings,
    message: str,
    *,
    people: int | None = None,
    meal_type: str | None = None,
    diet: str | None = None,
    allergens: list[str] | None = None,
    cuisine: str | None = None,
    budget_rupees: int | None = None,
    current_proposal: dict[str, Any] | None = None,
    extra_exclusions: list[str] | None = None,
) -> dict[str, Any]:
    """Compose or modify a backend-validated meal combination."""
    profile = c.profile_of(session, user)
    parsed = parse_meal_request(message)

    # Start from previous proposal constraints when this is a follow-up edit.
    eff_people = people or parsed.get("people") or (current_proposal.get("people") if current_proposal else None)
    eff_meal = meal_type or parsed.get("meal_type")
    eff_vegan = bool(parsed.get("vegan")) or (diet == "vegan")
    req_diet = (diet if diet and diet != "vegan" else None) or parsed.get("diet")
    eff_diet = _stricter_diet(profile.diet, req_diet) if req_diet else profile.diet

    merged_allergens = _normalize_allergen_list(
        [*profile.allergens, *(allergens or []), *parsed.get("allergens", [])]
    )
    exclusions = sorted(set([*(extra_exclusions or []), *parsed.get("exclusions", [])]))
    is_followup = any(
        k in parsed for k in ("cheaper", "want_dessert", "replace_target", "add_target", "remove_target")
    )
    eff_cuisine = (
        cuisine
        or parsed.get("cuisine")
        or (current_proposal.get("cuisine") if current_proposal and is_followup else None)
    )

    req_budget = (budget_rupees * 100) if budget_rupees is not None else parsed.get("budget_paise")
    eff_budget = req_budget if req_budget is not None else profile.default_budget_paise
    cheaper = bool(parsed.get("cheaper"))
    want_dessert = bool(parsed.get("want_dessert"))

    constraints = {
        "city": profile.city,
        "people": eff_people or 1,
        "meal_type": eff_meal,
        "diet": eff_diet,
        "vegan": eff_vegan,
        "allergens": merged_allergens,
        "exclusions": exclusions,
        "cuisine": eff_cuisine,
        "budget_paise": eff_budget,
    }

    # If the user gave a very vague prompt with no prior proposal and missing people/budget, ask concisely.
    missing: list[str] = []
    if eff_people is None and current_proposal is None:
        missing.append("people")
    if eff_budget is None and current_proposal is None:
        missing.append("budget")
    if missing and not message.strip():
        return {
            "status": "NEEDS_CLARIFICATION",
            "proposal": None,
            "alternatives": [],
            "constraints": constraints,
            "missing_fields": missing,
            "clarification": (
                f"Please tell me {', '.join(missing)} "
                "(for example: 'Dinner for 2, vegetarian, under ₹700')."
            ),
            "reasons": [],
            "explanation": f"To build the right meal in {profile.city}, please share: {', '.join(missing)}.",
        }

    eff_people = eff_people or 1
    constraints["people"] = eff_people

    # Direct follow-up modification on an existing proposal (remove / replace / add dish)
    if current_proposal and (
        parsed.get("remove_target") or parsed.get("replace_target") or parsed.get("add_target")
    ):
        modified = _modify_existing(
            session, user, settings, profile, current_proposal, parsed,
            eff_diet, merged_allergens, eff_vegan, exclusions, eff_budget, eff_people,
        )
        if modified is not None:
            return {
                "status": "PROPOSED",
                "proposal": modified,
                "alternatives": [],
                "constraints": constraints,
                "missing_fields": [],
                "clarification": None,
                "reasons": [],
                "explanation": _default_explanation(modified, constraints),
            }

    # Query real open restaurants in the user's city within the active data mode.
    stmt = select(Restaurant).where(
        func.lower(Restaurant.city) == profile.city.lower(),
        in_mode(Restaurant, settings),
    )
    if eff_cuisine:
        stmt = stmt.where(func.lower(Restaurant.cuisine) == eff_cuisine.lower())

    all_matching_restaurants = list(session.scalars(stmt.order_by(Restaurant.id)))
    open_restaurants = [r for r in all_matching_restaurants if r.is_open is True]

    reasons: list[str] = []
    if not all_matching_restaurants:
        reasons.append(
            f"No {eff_cuisine + ' ' if eff_cuisine else ''}restaurants are listed in {profile.city} "
            "in the current catalogue."
        )
    elif not open_restaurants:
        reasons.append(
            f"Matching {eff_cuisine + ' ' if eff_cuisine else ''}restaurants in {profile.city} are currently closed."
        )

    candidates: list[dict[str, Any]] = []
    any_safe_dish = False
    for r in open_restaurants:
        eligible: list[Dish] = []
        for d in r.dishes:
            if is_dish_safe(d, profile, settings, eff_diet, merged_allergens, eff_vegan, exclusions) is None:
                eligible.append(d)
        if eligible:
            any_safe_dish = True
            combo = _build_combo_for_restaurant(r, eligible, eff_people, eff_budget, settings, cheaper, want_dessert)
            if combo is not None:
                candidates.append(combo)

    if not candidates:
        if open_restaurants and not any_safe_dish:
            reasons.append(
                "No dishes at open restaurants passed your strict dietary, allergen, vegan, or exclusion filters."
            )
        elif any_safe_dish and eff_budget is not None:
            reasons.append(
                f"Safe dishes exist, but none fit inside your ₹{eff_budget / 100:,.0f} budget "
                "once delivery, packaging, and tax are included."
            )
        return {
            "status": "NO_MATCH",
            "proposal": None,
            "alternatives": [],
            "constraints": constraints,
            "missing_fields": [],
            "clarification": (
                "Would you like to adjust your cuisine, exclusions, or budget? "
                "I will not relax any dietary or allergen constraint without your permission."
            ),
            "reasons": reasons or ["No suitable meal combination matched your constraints."],
            "explanation": (
                " ".join(reasons)
                + " Tell me if you would like to change your cuisine or budget — "
                "dietary and allergen safety rules were kept strictly enforced."
            ),
        }

    # Sort: cheaper first when requested, otherwise prefer balanced variety, higher rating, and good price.
    if cheaper:
        candidates.sort(key=lambda p: (p["pricing"]["total_paise"], -float(p["rating"] or 0)))
    else:
        candidates.sort(key=lambda p: (-len(p["roles"]), -float(p["rating"] or 0), p["pricing"]["total_paise"]))

    best = candidates[0]
    alternatives = candidates[1:4]
    clarification = (
        "You can say 'replace <dish>', 'remove <dish>', 'add a dessert', "
        f"'make it cheaper', or 'for {eff_people + 1} people'."
    )
    return {
        "status": "PROPOSED",
        "proposal": best,
        "alternatives": alternatives,
        "constraints": constraints,
        "missing_fields": missing,
        "clarification": clarification,
        "reasons": [],
        "explanation": _default_explanation(best, constraints),
    }


def _modify_existing(
    session: Session,
    user: User,
    settings: Settings,
    profile: UserProfile,
    current: dict[str, Any],
    parsed: dict[str, Any],
    eff_diet: str,
    merged_allergens: list[str],
    eff_vegan: bool,
    exclusions: list[str],
    eff_budget: int | None,
    eff_people: int,
) -> dict[str, Any] | None:
    r_key = resolve(session, settings, Restaurant, str(current.get("restaurant_id", "")))
    restaurant = session.get(Restaurant, r_key) if r_key else None
    if restaurant is None or restaurant.is_open is not True:
        return None

    dish_by_ref: dict[str, Dish] = {}
    safe_dishes: list[Dish] = []
    for d in restaurant.dishes:
        if is_dish_safe(d, profile, settings, eff_diet, merged_allergens, eff_vegan, exclusions) is None:
            dish_by_ref[public_id(d)] = d
            dish_by_ref[str(d.id)] = d
            safe_dishes.append(d)

    lines: list[tuple[Dish, int]] = []
    for item in current.get("items") or []:
        found = dish_by_ref.get(str(item.get("dish_id", "")))
        if found is not None:
            lines.append((found, max(1, min(c.MAX_QUANTITY, int(item.get("quantity", 1))))))

    # Apply remove
    if target := parsed.get("remove_target"):
        needle = target.casefold()
        kept = [
            (d, q) for d, q in lines
            if needle not in d.name.casefold() and needle != dish_role(d.name, restaurant.cuisine)
        ]
        if kept and len(kept) < len(lines):
            lines = kept

    # Apply replace
    if target := parsed.get("replace_target"):
        needle = target.casefold()
        idx = next(
            (
                i for i, (d, _) in enumerate(lines)
                if needle in d.name.casefold() or needle == dish_role(d.name, restaurant.cuisine)
            ),
            None,
        )
        if idx is not None:
            old_dish, old_qty = lines[idx]
            used_bases = {_strip_variant(d.name) for d, _ in lines}
            replacements = sorted(
                [d for d in safe_dishes if d.id != old_dish.id and _strip_variant(d.name) not in used_bases],
                key=lambda d: (abs(d.price_paise - old_dish.price_paise), d.price_paise),
            )
            for cand in replacements:
                trial = [*lines]
                trial[idx] = (cand, old_qty)
                total = c.price([(x.price_paise, q) for x, q in trial], settings)["total_paise"]
                if eff_budget is None or total <= eff_budget:
                    lines = trial
                    break

    # Apply add (e.g. "add a dessert")
    if target := parsed.get("add_target"):
        needle = target.casefold()
        used_ids = {d.id for d, _ in lines}
        matches = sorted(
            [
                d for d in safe_dishes
                if d.id not in used_ids
                and (
                    needle in d.name.casefold()
                    or (needle in {"dessert", "sweet"} and dish_role(d.name, restaurant.cuisine) == "dessert")
                )
            ],
            key=lambda d: d.price_paise,
        )
        for cand in matches:
            trial = [*lines, (cand, 1)]
            total = c.price([(x.price_paise, q) for x, q in trial], settings)["total_paise"]
            if eff_budget is None or total <= eff_budget:
                lines = trial
                break

    if not lines:
        return None
    amounts = c.price([(d.price_paise, q) for d, q in lines], settings)
    if eff_budget is not None and amounts["total_paise"] > eff_budget:
        return None

    return {
        "restaurant_id": public_id(restaurant),
        "restaurant_name": restaurant.name,
        "city": restaurant.city,
        "cuisine": restaurant.cuisine,
        "rating": str(restaurant.rating) if restaurant.rating is not None else None,
        "price_band": restaurant.price_band,
        "is_open": bool(restaurant.is_open),
        "items": [_item_dict(d, restaurant, q) for d, q in lines],
        "pricing": amounts,
        "roles": sorted({dish_role(d.name, restaurant.cuisine) for d, _ in lines}),
        "people": eff_people,
        "serving_info": "unverified",
        "quantity_note": (
            "Suggested quantities based on group size; official catalogue does not include verified serving sizes."
        ),
        "requires_high_value_approval": amounts["total_paise"] > c.HIGH_VALUE_PAISE,
    }


def add_meal_to_cart(
    session: Session,
    user: User,
    settings: Settings,
    now: datetime,
    request_id: uuid.UUID,
    items: list[dict[str, Any]],
    replace_cart: bool = True,
    max_total_paise: int | None = None,
) -> dict[str, Any]:
    """Atomically validate every meal item and add through existing commerce.add_item."""
    if not items:
        raise CommerceError("EMPTY_MEAL", 422)

    profile = c.lock_user(session, user)
    payload = fingerprint({
        "items": sorted(
            [{"dish_id": str(i["dish_id"]), "quantity": int(i["quantity"])} for i in items],
            key=lambda x: x["dish_id"],
        ),
        "replace_cart": replace_cart,
        "max_total_paise": max_total_paise,
    })
    if (row := find(session, user.id, "meal_add", request_id, payload)) and row.response is not None:
        return dict(row.response)

    # Resolve & validate ALL dishes before touching the cart (all-or-nothing).
    resolved: list[tuple[Dish, int]] = []
    restaurant_ids: set[uuid.UUID] = set()
    for entry in items:
        qty = int(entry["quantity"])
        if qty < 1 or qty > c.MAX_QUANTITY:
            raise CommerceError("INVALID_QUANTITY", 422)
        d_key = resolve(session, settings, Dish, str(entry["dish_id"]))
        dish = session.get(Dish, d_key) if d_key else None
        if dish is None:
            raise CommerceError("DISH_NOT_FOUND", 404)
        if dish.restaurant.is_open is not True:
            raise CommerceError("RESTAURANT_CLOSED")
        if not dish.is_available:
            raise CommerceError("DISH_UNAVAILABLE")
        if reason := c.block_reason(dish, profile, settings):
            raise CommerceError(reason)
        restaurant_ids.add(dish.restaurant_id)
        resolved.append((dish, qty))

    if len(restaurant_ids) != 1:
        raise CommerceError("RESTAURANT_CONFLICT", 409)

    cap = c.budget_cap(profile, max_total_paise)
    projected = c.price([(d.price_paise, q) for d, q in resolved], settings)
    if replace_cart:
        c.check_budget(projected["total_paise"], cap)

    if replace_cart:
        c.clear_cart(session, user, now)

    for idx, (dish, qty) in enumerate(resolved):
        c.add_item(
            session, user, settings, now, dish.id, qty,
            replace=(replace_cart and idx == 0),
            max_total_paise=max_total_paise,
        )

    session.flush()
    result: dict[str, Any] = jsonable_encoder(c.view_cart(session, user, settings))
    session.add(IdempotencyKey(
        user_id=user.id, scope="meal_add", request_id=request_id,
        payload_hash=payload, response=result,
    ))
    return result
