"""Stored request results, keyed by (user, scope, request_id). A row with no response is unfinished."""
import hashlib
import json
import uuid
from datetime import datetime
from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import Dish, IdempotencyKey, User
from app.services import commerce as c
from app.services.commerce import CommerceError
from app.services.ids import resolve


def fingerprint(payload: dict[str, Any]) -> str:
    text = json.dumps(jsonable_encoder(payload), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def find(session: Session, user_id: uuid.UUID, scope: str, request_id: uuid.UUID,
         payload_hash: str) -> IdempotencyKey | None:
    """The stored row, or None. Reusing an ID for different content is an error."""
    row = session.get(IdempotencyKey, (user_id, scope, request_id), populate_existing=True)
    if row is not None and row.payload_hash != payload_hash:
        raise CommerceError("REQUEST_ID_REUSED", 409)
    return row


def add_once(session: Session, user: User, settings: Settings, now: datetime, request_id: uuid.UUID | None,
             dish_ref: str | uuid.UUID, quantity: int, replace_cart: bool,
             max_total_paise: int | None) -> dict[str, Any]:
    """Cart addition shared by REST and MCP. With an ID, the key and the change commit together,
    so the caller must commit. A repeat returns the saved cart and changes nothing."""
    payload = ""
    dish_id = resolve(session, settings, Dish, dish_ref)
    if dish_id is None:
        raise CommerceError("DISH_NOT_FOUND", 404)
    if request_id:
        c.lock_user(session, user)  # duplicates queue here and then see the stored row
        payload = fingerprint({"dish_id": dish_id, "quantity": quantity, "replace_cart": replace_cart,
                               "max_total_paise": max_total_paise})
        if (row := find(session, user.id, "cart_add", request_id, payload)) and row.response is not None:
            return dict(row.response)
    c.add_item(session, user, settings, now, dish_id, quantity, replace_cart, max_total_paise)
    session.flush()
    result: dict[str, Any] = jsonable_encoder(c.view_cart(session, user, settings))
    if request_id:
        session.add(IdempotencyKey(user_id=user.id, scope="cart_add", request_id=request_id,
                                   payload_hash=payload, response=result))
    return result
