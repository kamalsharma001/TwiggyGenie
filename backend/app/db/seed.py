"""Idempotent batched PostgreSQL bulk upsert. Never deletes. Run: python -m app.db.seed [catalog.json]"""
import json
import sys
import uuid
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import Table, literal_column, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import ROOT, get_settings
from app.db.session import get_engine
from app.models import Dish, Restaurant

BATCH_SIZE = 500
DISH_DIETS = frozenset({"veg", "egg", "nonveg"})


def uid(source: str, kind: str, source_id: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"twiggy:{source}:{kind}:{source_id}")


def is_int(value: Any) -> bool:
    return type(value) is int


def values(kind: str, r: dict[str, Any], source: str) -> dict[str, Any]:
    required = ["id", "name"] + (["city"] if kind == "restaurant" else ["restaurant_id", "price_paise"])
    missing = [k for k in required if r.get(k) in (None, "")]
    if missing:
        raise ValueError(f"missing {', '.join(missing)}")
    for key in ("is_open", "available", "jain_friendly"):
        if r.get(key) is not None and type(r[key]) is not bool:
            raise ValueError(f"{key} must be true, false or null")
    for key in ("price_paise", "prep_minutes", "spice_level"):
        if r.get(key) is not None and not is_int(r[key]):
            raise ValueError(f"{key} must be an integer")
    allergens = r.get("allergens")
    listed = isinstance(allergens, list) and all(isinstance(a, str) for a in allergens)
    if allergens is not None and not listed:
        raise ValueError("allergens must be a list of strings or null")
    common = {"source": source, "source_id": str(r["id"]), "name": r["name"],
              "description": r.get("description"),
              "rating": None if r.get("rating") is None else Decimal(str(r["rating"])),
              "is_synthetic": source == "synthetic", "source_payload": r.get("source_payload", r)}
    if kind == "restaurant":
        return common | {k: r.get(k) for k in ("city", "cuisine", "latitude", "longitude", "is_open",
                                              "price_band", "open_hours")}
    keys = ("diet", "jain_friendly", "allergens", "spice_level", "price_paise", "prep_minutes")
    return common | {k: r.get(k) for k in keys} | {
        "restaurant_id": uid(source, "restaurant", str(r["restaurant_id"])),
        "is_available": r.get("available") is True}


def _check_constraints(kind: str, data: dict[str, Any]) -> None:
    """Reject rows violating table CHECK constraints before bulk upsert so valid siblings succeed."""
    rating = data.get("rating")
    if rating is not None and not (Decimal("0") <= rating <= Decimal("5")):
        raise IntegrityError("rating out of range", {}, Exception("rating_range"))
    if kind == "restaurant":
        price_band = data.get("price_band")
        if price_band is not None and not (is_int(price_band) and 1 <= price_band <= 4):
            raise IntegrityError("price_band out of range", {}, Exception("price_band"))
        return
    if data.get("diet") is not None and data["diet"] not in DISH_DIETS:
        raise IntegrityError("invalid dish diet", {}, Exception("dish_diet"))
    price_paise = data["price_paise"]
    if price_paise < 0:
        raise IntegrityError("negative price_paise", {}, Exception("price"))
    prep = data.get("prep_minutes")
    if prep is not None and prep < 0:
        raise IntegrityError("negative prep_minutes", {}, Exception("prep"))
    spice = data.get("spice_level")
    if spice is not None and not (0 <= spice <= 5):
        raise IntegrityError("spice_level out of range", {}, Exception("spice"))
    if data.get("jain_friendly") and data.get("diet") != "veg":
        raise IntegrityError("jain_friendly must be veg", {}, Exception("jain_is_veg"))


def _upsert_batch(session: Session, model: type[Restaurant] | type[Dish],
                  batch: list[dict[str, Any]]) -> tuple[int, int, int]:
    """Bulk upsert on (source, source_id); skip unchanged rows via IS DISTINCT FROM."""
    table = model.__table__
    assert isinstance(table, Table)
    update_cols = [c.name for c in table.columns if c.name not in ("id", "source", "source_id")]
    stmt = pg_insert(table).values(batch)
    set_map = {col: stmt.excluded[col] for col in update_cols}
    changed = or_(*(table.c[col].is_distinct_from(stmt.excluded[col]) for col in update_cols))
    returning_stmt: Any = stmt.on_conflict_do_update(
        index_elements=["source", "source_id"],
        set_=set_map,
        where=changed,
    ).returning(literal_column("(xmax = 0)").label("is_insert"))
    flags = list(session.scalars(returning_stmt))
    inserted = sum(1 for is_insert in flags if is_insert)
    updated = len(flags) - inserted
    skipped = len(batch) - len(flags)
    return inserted, updated, skipped


def seed(session: Session, catalog: dict[str, list[dict[str, Any]]],
         source: str = "official", batch_size: int = BATCH_SIZE) -> dict[str, Any]:
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")
    report: dict[str, Any] = {"source": source, "failures": []}
    known_restaurants: set[uuid.UUID] = set()

    for kind, model, key in (("restaurant", Restaurant, "restaurants"), ("dish", Dish, "dishes")):
        counts = Counter(inserted=0, updated=0, skipped=0, failed=0)
        seen: set[str] = set()
        valid: list[tuple[int, dict[str, Any], dict[str, Any]]] = []

        for n, record in enumerate(catalog[key]):
            try:
                data = values(kind, record, source)
                if data["source_id"] in seen:
                    raise ValueError("duplicate id in input")
                seen.add(data["source_id"])
                _check_constraints(kind, data)
                row_id = uid(source, kind, data["source_id"])
                valid.append((n, record, {"id": row_id, **data}))
            except (ValueError, ArithmeticError, TypeError, IntegrityError) as exc:
                counts["failed"] += 1
                reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
                report["failures"].append({"kind": kind, "row": n, "id": record.get("id"), "reason": reason})

        if kind == "dish" and valid:
            needed = {row["restaurant_id"] for _, _, row in valid} - known_restaurants
            if needed:
                existing = session.scalars(select(Restaurant.id).where(Restaurant.id.in_(needed)))
                known_restaurants.update(existing)
            checked: list[dict[str, Any]] = []
            for n, record, row in valid:
                if row["restaurant_id"] not in known_restaurants:
                    counts["failed"] += 1
                    report["failures"].append({
                        "kind": kind, "row": n, "id": record.get("id"), "reason": "IntegrityError",
                    })
                else:
                    checked.append(row)
            rows = checked
        else:
            rows = [row for _, _, row in valid]
            if kind == "restaurant":
                known_restaurants.update(row["id"] for row in rows)

        total_batches = (len(rows) + batch_size - 1) // batch_size if rows else 0
        for idx in range(total_batches):
            batch = rows[idx * batch_size : (idx + 1) * batch_size]
            ins, upd, skp = _upsert_batch(session, model, batch)
            counts["inserted"] += ins
            counts["updated"] += upd
            counts["skipped"] += skp
            print(
                f"[seed] {key} batch {idx + 1}/{total_batches}: "
                f"inserted={ins} updated={upd} skipped={skp}",
                file=sys.stderr,
                flush=True,
            )

        report[key] = dict(counts)
    return report


def main() -> None:
    url = get_settings().database_url
    if url is None:
        raise SystemExit("DATABASE_URL is not set")
    if len(sys.argv) > 1:
        path = Path(sys.argv[1])
        source = sys.argv[2] if len(sys.argv) > 2 else "official"
        catalog = json.loads(path.read_text(encoding="utf-8"))
    else:
        from app.db import official
        folder = ROOT / "data" / "official"
        restaurants, dishes = official.read(folder)
        errors = official.validate(restaurants, dishes)
        if errors:
            raise SystemExit(f"Official dataset validation failed: {len(errors)} error(s)")
        catalog = official.convert(restaurants, dishes)
        source = "official"
    with Session(get_engine(url.get_secret_value())) as session, session.begin():
        report = seed(session, catalog, source)
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / "seed_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "failures"}))
    sys.exit(1 if report["failures"] else 0)


if __name__ == "__main__":
    main()
