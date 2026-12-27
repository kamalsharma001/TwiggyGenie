import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt
from sqlalchemy.orm import Session

from app.api.deps import Config, Current, Db, bearer
from app.auth.security import AuthError, authenticate
from app.services import catalog
from app.services import commerce as c
from app.services.idempotency import add_once

router = APIRouter(prefix="/api")

def clock() -> datetime:
    return datetime.now(UTC)

Now = Annotated[datetime, Depends(clock)]
Quantity = Annotated[StrictInt, Field(ge=1, le=c.MAX_QUANTITY)]

class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")

Ref = Annotated[str, Field(max_length=36)]
Money = Annotated[StrictInt, Field(gt=0, le=100_000_000)]

class Add(Body):
    max_total_paise: Money | None = None
    dish_id: Ref
    quantity: Quantity = 1
    replace_cart: StrictBool = False
    request_id: uuid.UUID | None = None

class Change(Body):
    max_total_paise: Money | None = None
    quantity: Quantity

class Preview(Body):
    max_total_paise: Money | None = None

class Place(Body):
    confirmation_id: Annotated[str, Field(max_length=100)]
    approval_id: Annotated[str, Field(max_length=100)] | None = None

@router.get("/restaurants")
def search(principal: Current, session: Db, settings: Config, city: str | None = None,
           cuisine: str | None = None, vegetarian_only: bool = False,
           max_price_paise: Annotated[int | None, Query(ge=0)] = None,
           min_rating: Annotated[float | None, Query(ge=0, le=5)] = None,
           max_eta_minutes: Annotated[int | None, Query(ge=0)] = None, open_only: bool = True,
           sort: Literal["rating", "eta", "price"] = "rating",
           limit: Annotated[int, Query(ge=1, le=50)] = 10,
           offset: Annotated[int, Query(ge=0)] = 0,
           query: Annotated[str | None, Query(max_length=100)] = None) -> dict[str, Any]:
    return catalog.search(session, principal.user, settings, city, cuisine, vegetarian_only,
                          max_price_paise, min_rating, max_eta_minutes, open_only, sort, limit, offset, query)

@router.get("/restaurants/{restaurant_id}")
def restaurant(restaurant_id: Ref, _: Current, session: Db,
               settings: Config) -> dict[str, Any]:
    return catalog.restaurant_view(catalog.get_restaurant(session, settings, restaurant_id))

@router.get("/restaurants/{restaurant_id}/menu")
def menu(restaurant_id: Ref, principal: Current, session: Db, settings: Config) -> dict[str, Any]:
    return catalog.menu(session, principal.user, settings, restaurant_id)

@router.get("/dishes")
def dishes(principal: Current, session: Db, settings: Config,
           query: Annotated[str, Query(max_length=100)] = "", city: str | None = None, cuisine: str | None = None,
           limit: Annotated[int, Query(ge=1, le=50)] = 20,
           offset: Annotated[int, Query(ge=0)] = 0) -> dict[str, Any]:
    return catalog.search_dishes(session, principal.user, settings, query, city, cuisine, limit, offset)

@router.get("/dishes/{dish_id}")
def dish(dish_id: Ref, principal: Current, session: Db, settings: Config) -> dict[str, Any]:
    return catalog.dish_detail(session, principal.user, settings, dish_id)

@router.get("/cart")
def cart(principal: Current, session: Db, settings: Config) -> dict[str, Any]:
    return c.view_cart(session, principal.user, settings)

def done(session: Db, principal: Current, settings: Config) -> dict[str, Any]:
    session.commit()
    return c.view_cart(session, principal.user, settings)

@router.post("/cart/items")
def add(body: Add, principal: Current, session: Db, settings: Config, now: Now) -> dict[str, Any]:
    result = add_once(session, principal.user, settings, now, body.request_id, body.dish_id, body.quantity,
                      body.replace_cart, body.max_total_paise)
    session.commit()
    return result

@router.patch("/cart/items/{item_id}")
def change(item_id: uuid.UUID, body: Change, principal: Current, session: Db, settings: Config,
           now: Now) -> dict[str, Any]:
    c.change_item(session, principal.user, settings, now, item_id, body.quantity, body.max_total_paise)
    return done(session, principal, settings)

@router.delete("/cart/items/{item_id}")
def remove(item_id: uuid.UUID, principal: Current, session: Db, settings: Config,
           now: Now) -> dict[str, Any]:
    c.change_item(session, principal.user, settings, now, item_id, None)
    return done(session, principal, settings)

@router.delete("/cart")
def clear(principal: Current, session: Db, settings: Config, now: Now) -> dict[str, Any]:
    c.clear_cart(session, principal.user, now)
    return done(session, principal, settings)

@router.post("/orders/preview")
def preview(body: Preview, principal: Current, session: Db, settings: Config, now: Now) -> dict[str, Any]:
    result = c.preview_order(session, principal.user, settings, now, body.max_total_paise)
    session.commit()
    return result

@router.post("/orders")
def place(body: Place, principal: Current, session: Db, settings: Config, now: Now) -> dict[str, Any]:
    result = c.place_order(session, principal.user, settings, now, body.confirmation_id, body.approval_id)
    session.commit()
    return result

@router.get("/orders")
def orders(principal: Current, session: Db, state: Literal["all", "active", "past"] = "all",
           limit: Annotated[int, Query(ge=1, le=50)] = 20,
           offset: Annotated[int, Query(ge=0)] = 0) -> dict[str, Any]:
    return c.list_orders(session, principal.user, state, limit, offset)

@router.get("/orders/{order_id}")
def track(order_id: uuid.UUID, principal: Current, session: Db,
          after: str | None = None) -> dict[str, Any]:
    return c.track_order(session, principal.user, order_id, after)

def sse(event: str, data: dict[str, Any], event_id: str | None = None) -> str:
    head = f"id: {event_id}\n" if event_id else ""
    return f"{head}event: {event}\ndata: {json.dumps(data)}\n\n"

@router.get("/orders/{order_id}/stream")
def stream(order_id: uuid.UUID, principal: Current, session: Db, settings: Config,
           credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer)],
           last_event_id: Annotated[str | None, Header()] = None) -> StreamingResponse:
    """Snapshot, then events after Last-Event-ID, then new ones until terminal or the time limit."""
    c.own_order(session, principal.user, order_id)
    engine = session.get_bind()
    token = credentials.credentials
    session.close()  # do not hold a pooled connection for the life of the stream

    def read(cursor: str | None) -> tuple[str, list[dict[str, Any]]]:
        with Session(engine) as fresh:
            user, _, _ = authenticate(fresh, token, settings)  # revocation applies mid-stream
            status = c.own_order(fresh, user, order_id).status
            return status, c.events_after(fresh, order_id, cursor)

    async def body() -> AsyncIterator[str]:
        cursor, first = last_event_id, True
        deadline = time.monotonic() + settings.sse_max_seconds
        while True:
            try:
                status, events = await run_in_threadpool(read, cursor)
            except AuthError:
                return
            if first:
                yield sse("snapshot", {"order_id": str(order_id), "status": status})
                first = False
            for event in events:
                cursor = event["id"]
                yield sse("status", event, cursor)
            if status in ("DELIVERED", "CANCELLED") or time.monotonic() >= deadline:
                return
            await asyncio.sleep(1)

    return StreamingResponse(body(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

@router.post("/orders/{order_id}/cancel")
def cancel(order_id: uuid.UUID, principal: Current, session: Db, now: Now) -> dict[str, Any]:
    c.cancel_order(session, principal.user, order_id, now)
    session.commit()
    return c.track_order(session, principal.user, order_id)
