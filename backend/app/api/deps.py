import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.auth.security import AuthError, authenticate
from app.core.config import Settings, get_settings
from app.db.session import get_engine
from app.models import User

Config = Annotated[Settings, Depends(get_settings)]

def get_session(settings: Config) -> Iterator[Session]:
    if settings.database_url is None:
        raise HTTPException(503, "database not configured")
    with Session(get_engine(settings.database_url.get_secret_value())) as session:
        yield session

Db = Annotated[Session, Depends(get_session)]
bearer = HTTPBearer(auto_error=False)

def unauthorized() -> HTTPException:
    return HTTPException(401, "not authenticated", headers={"WWW-Authenticate": "Bearer"})

@dataclass
class Principal:
    user: User
    jti: uuid.UUID
    expires_at: datetime

def current(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
            session: Db, settings: Config) -> Principal:
    if credentials is None:
        raise unauthorized()
    try:
        return Principal(*authenticate(session, credentials.credentials, settings))
    except AuthError:
        raise unauthorized() from None

Current = Annotated[Principal, Depends(current)]
