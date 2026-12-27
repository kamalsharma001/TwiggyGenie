"""At-most-once execution of chat requests.

A PostgreSQL advisory lock is held for as long as a request runs. The database drops it if the
process or connection dies, so "unfinished row, lock free" means the earlier attempt was
interrupted. Such a request is never run again: the user gets the current verified state."""
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlalchemy import URL, Engine, create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.agent.service import handle_chat, report_interrupted
from app.core.config import Settings
from app.models import IdempotencyKey, User
from app.providers.provider import LLMProvider
from app.services.commerce import CommerceError
from app.services.idempotency import find, fingerprint


@lru_cache
def lock_engine(url: URL) -> Engine:
    # Unpooled: a lock held for a whole turn must not starve the pool the tool calls need.
    return create_engine(url, poolclass=NullPool, isolation_level="AUTOCOMMIT")


@contextmanager
def request_lock(session: Session, key: str) -> Iterator[bool]:
    bind = session.get_bind()
    assert isinstance(bind, Engine)
    with lock_engine(bind.url).connect() as connection:  # closing the connection releases the lock
        yield bool(connection.scalar(text("SELECT pg_try_advisory_lock(hashtextextended(:k, 0))"), {"k": key}))


def run_chat(session: Session, user: User, token: str, settings: Settings, provider: LLMProvider, message: str,
             conversation_id: uuid.UUID | None = None, action: dict[str, Any] | None = None,
             request_id: uuid.UUID | None = None, city: str | None = None) -> dict[str, Any]:
    if request_id is None:  # no ID, no retry protection
        result = handle_chat(session, user, token, settings, provider, message, conversation_id, action, city=city)
        session.commit()
        return result
    user_id = user.id
    fp_data: dict[str, Any] = {"message": message, "conversation_id": conversation_id, "action": action}
    if city:
        fp_data["city"] = city
    payload = fingerprint(fp_data)
    with request_lock(session, f"chat:{user_id}:{request_id}") as acquired:
        row = find(session, user_id, "chat", request_id, payload)
        if row is not None and row.response is not None:
            return dict(row.response)
        if not acquired:
            raise CommerceError("REQUEST_IN_PROGRESS", 409)
        interrupted = row is not None
        if row is None:
            row = IdempotencyKey(user_id=user_id, scope="chat", request_id=request_id, payload_hash=payload,
                                 conversation_id=conversation_id)
            session.add(row)
            session.commit()
        record = row

        def remember(created: uuid.UUID) -> None:  # committed together with a new conversation
            record.conversation_id = created

        try:
            if interrupted:
                result = report_interrupted(session, user, settings, message, record.conversation_id, remember)
            else:
                result = handle_chat(session, user, token, settings, provider, message, conversation_id, action,
                                     on_created=remember, city=city)
        except CommerceError as exc:
            if exc.code != "CONVERSATION_NOT_FOUND":  # anything else may follow a tool call: keep the row
                raise
            session.rollback()  # raised before any tool ran
            session.delete(record)
            session.commit()
            raise
        saved: dict[str, Any] = jsonable_encoder(result)
        record.response = saved
        session.commit()  # reply, conversation state and stored result become visible together
        return saved
