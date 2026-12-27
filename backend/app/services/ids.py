"""Which catalogue is live, and the identifiers clients see for it.

Rows keep internal UUIDs, so carts and orders are unaffected. Official rows are shown by their
official ID (R001, D0001) and accepted by either form."""
import uuid

from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import Dish, Restaurant


def public_id(row: Restaurant | Dish) -> str:
    return row.source_id if row.source == "official" else str(row.id)


def in_mode(model: type[Restaurant] | type[Dish], settings: Settings) -> ColumnElement[bool]:
    _ = settings
    return model.source == "official"


def is_live(row: Restaurant | Dish, settings: Settings) -> bool:
    _ = settings
    return row.source == "official"


def resolve(session: Session, settings: Settings, model: type[Restaurant] | type[Dish],
            ref: str | uuid.UUID) -> uuid.UUID | None:
    """Internal key for a UUID or a source ID of the live catalogue. None when there is no such row."""
    try:
        key = ref if isinstance(ref, uuid.UUID) else uuid.UUID(ref)
    except ValueError:
        return session.scalar(select(model.id).where(model.source_id == ref, in_mode(model, settings)))
    row = session.get(model, key)
    return key if isinstance(row, Restaurant | Dish) and is_live(row, settings) else None
