"""Official competition dataset: validate every record, then convert to the catalogue shape.

Nothing is repaired or dropped. Any problem is reported and the import does not run."""
import csv
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from app.auth.schemas import normalize_label

CITIES = ("Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune")
RESTAURANT_FIELDS = {"id", "name", "city", "cuisine", "description", "lat", "lng", "rating", "open_hours",
                     "is_open", "price_band"}
DISH_FIELDS = {"id", "restaurant_id", "name", "veg_type", "jain_friendly", "spice_level", "allergens", "price",
               "prep_minutes", "rating"}
Records = list[dict[str, Any]]


def read(folder: Path) -> tuple[Records, Records]:
    restaurants = json.loads((folder / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((folder / "dishes.json").read_text(encoding="utf-8"))
    return restaurants, dishes


def whole(value: Any, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


def number(value: Any, low: float, high: float) -> bool:
    return type(value) in (int, float) and low <= value <= high


def validate(restaurants: Records, dishes: Records) -> list[str]:
    errors: list[str] = []
    for label, rows, fields, expected in (
            ("restaurant", restaurants, RESTAURANT_FIELDS, [f"R{n:03}" for n in range(1, 121)]),
            ("dish", dishes, DISH_FIELDS, [f"D{n:04}" for n in range(1, 3001)])):
        ids = [str(r.get("id")) for r in rows]
        if len(rows) != len(expected):
            errors.append(f"expected {len(expected)} {label} records, found {len(rows)}")
        if duplicates := [i for i, n in Counter(ids).items() if n > 1]:
            errors.append(f"duplicate {label} ids: {duplicates[:5]}")
        if set(ids) != set(expected):
            errors.append(f"{label} ids do not match {expected[0]}..{expected[-1]}")
        errors += [f"{r.get('id')}: fields differ {sorted(set(r) ^ fields)}" for r in rows if set(r) != fields]
    if errors:
        return errors
    known = {r["id"] for r in restaurants}
    for r in restaurants:
        checks = {"name": bool(str(r["name"]).strip()), "city": r["city"] in CITIES,
                  "lat": number(r["lat"], 6, 38), "lng": number(r["lng"], 68, 98),
                  "rating": number(r["rating"], 0, 5), "is_open": type(r["is_open"]) is bool,
                  "price_band": whole(r["price_band"], 1, 4),
                  "open_hours": re.fullmatch(r"\d\d:\d\d-\d\d:\d\d", str(r["open_hours"])) is not None}
        errors += [f"{r['id']}: invalid {field}" for field, ok in checks.items() if not ok]
    for d in dishes:
        labels = d["allergens"]
        recognised = isinstance(labels, list) and all(
            isinstance(a, str) and normalize_label(a) is not None for a in labels)
        checks = {"name": bool(str(d["name"]).strip()), "restaurant_id": d["restaurant_id"] in known,
                  "veg_type": d["veg_type"] in ("veg", "egg", "nonveg"),
                  "jain_friendly": type(d["jain_friendly"]) is bool
                  and (not d["jain_friendly"] or d["veg_type"] == "veg"),
                  "spice_level": whole(d["spice_level"], 0, 5), "allergens": recognised,
                  "price": whole(d["price"], 1, 100_000), "prep_minutes": whole(d["prep_minutes"], 0, 240),
                  "rating": number(d["rating"], 0, 5)}
        errors += [f"{d['id']}: invalid {field}" for field, ok in checks.items() if not ok]
    if missing := set(CITIES) - {r["city"] for r in restaurants}:
        errors.append(f"cities without restaurants: {sorted(missing)}")
    return errors


def convert(restaurants: Records, dishes: Records) -> dict[str, Records]:
    """Rupees become integer paise. The dataset has no per-dish availability, so every dish is
    available and `is_open` alone closes a restaurant. The original record is kept in source_payload."""
    return {
        "restaurants": [{**r, "latitude": r["lat"], "longitude": r["lng"], "source_payload": r}
                        for r in restaurants],
        "dishes": [{**d, "diet": d["veg_type"], "price_paise": d["price"] * 100, "available": True,
                    "source_payload": d} for d in dishes]}


def statistics(folder: Path, restaurants: Records, dishes: Records) -> dict[str, Any]:
    with (folder / "restaurants.csv").open(encoding="utf-8-sig") as a, \
            (folder / "dishes.csv").open(encoding="utf-8-sig") as b:
        csv_rows = {"restaurants": sum(1 for _ in csv.DictReader(a)), "dishes": sum(1 for _ in csv.DictReader(b))}
    return {
        "restaurants": len(restaurants), "dishes": len(dishes), "csv_rows": csv_rows,
        "cities": dict(Counter(r["city"] for r in restaurants)),
        "closed_restaurants": sorted(r["id"] for r in restaurants if not r["is_open"]),
        "price_bands": dict(sorted(Counter(r["price_band"] for r in restaurants).items())),
        "open_hours": dict(Counter(r["open_hours"] for r in restaurants)),
        "veg_type": dict(Counter(d["veg_type"] for d in dishes)),
        "jain_friendly": sum(d["jain_friendly"] for d in dishes),
        "spice_levels": dict(sorted(Counter(d["spice_level"] for d in dishes).items())),
        "allergen_labels": dict(sorted(Counter(a for d in dishes for a in d["allergens"]).items())),
        "dishes_with_no_declared_allergen": sum(not d["allergens"] for d in dishes),
        "price_rupees": [min(d["price"] for d in dishes), max(d["price"] for d in dishes)],
        "sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.iterdir())
                   if p.is_file()}}
