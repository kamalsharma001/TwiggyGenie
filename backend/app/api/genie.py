import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy import select

from app.agent.requests import run_chat
from app.agent.service import get_conversation
from app.agent.state import ConversationState
from app.api.deps import Config, Current, Db, bearer
from app.api.limit import limit
from app.models import Message
from app.providers.provider import get_provider

router = APIRouter(prefix="/api/genie")

class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["add_to_cart", "preview", "menu"]
    dish_id: Annotated[str, Field(max_length=36)] | None = None
    restaurant_id: Annotated[str, Field(max_length=36)] | None = None
    quantity: Annotated[StrictInt, Field(ge=1, le=20)] = 1

class Chat(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: Annotated[str, Field(min_length=1, max_length=4000)]
    conversation_id: uuid.UUID | None = None
    request_id: uuid.UUID | None = None
    city: Annotated[str, Field(max_length=100)] | None = None
    action: Action | None = None

@router.post("/chat", dependencies=[Depends(limit("chat"))])
def chat(body: Chat, principal: Current, session: Db, settings: Config,
         credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer)]) -> dict[str, Any]:
    action = body.action.model_dump(exclude_none=True) if body.action else None
    if action and ((action["type"] == "add_to_cart" and "dish_id" not in action)
                   or (action["type"] == "menu" and "restaurant_id" not in action)):
        from app.services.commerce import CommerceError
        raise CommerceError("INVALID_ACTION", 422)
    return run_chat(session, principal.user, credentials.credentials, settings, get_provider(settings),
                    body.message, body.conversation_id, action, body.request_id, body.city)

@router.get("/conversations/{conversation_id}")
def conversation(conversation_id: uuid.UUID, principal: Current, session: Db) -> dict[str, Any]:
    conv = get_conversation(session, principal.user, conversation_id, lock=False)
    state = ConversationState.model_validate(conv.state or {})
    rows = session.scalars(select(Message).where(Message.conversation_id == conv.id)
                           .order_by(Message.created_at, Message.id)).all()
    return {"conversation_id": conv.id, "phase": state.phase,
            "preview": state.pending.preview if state.pending else None,
            "messages": [{"role": m.role, "content": m.content, "at": m.created_at} for m in rows]}
