"""Framework-independent so the Phase 5 MCP server can reuse authenticate()."""
import uuid
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import RevokedToken, User

ISSUER = AUDIENCE = "twiggy-genie"
hasher = PasswordHasher()  # Argon2id
DUMMY_HASH = hasher.hash("timing-equaliser-only")

class AuthError(Exception):
    pass

class AuthNotConfigured(Exception):
    pass

def secret(settings: Settings) -> str:
    value = settings.jwt_secret.get_secret_value() if settings.jwt_secret else ""
    if len(value.encode()) < 32:
        raise AuthNotConfigured
    return value

def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return hasher.verify(password_hash or DUMMY_HASH, password) and password_hash is not None
    except (Argon2Error, InvalidHashError):
        return False

def issue_token(user_id: uuid.UUID, settings: Settings, minutes: int) -> str:
    now = datetime.now(UTC)
    claims = {"sub": str(user_id), "jti": str(uuid.uuid4()), "iat": now,
              "exp": now + timedelta(minutes=minutes), "iss": ISSUER, "aud": AUDIENCE}
    return jwt.encode(claims, secret(settings), algorithm="HS256")

def authenticate(session: Session, token: str, settings: Settings) -> tuple[User, uuid.UUID, datetime]:
    key = secret(settings)
    try:
        claims = jwt.decode(token, key, algorithms=["HS256"], issuer=ISSUER, audience=AUDIENCE,
                            options={"require": ["sub", "jti", "iat", "exp", "iss", "aud"]})
        user_id, jti = uuid.UUID(claims["sub"]), uuid.UUID(claims["jti"])
    except (jwt.InvalidTokenError, ValueError, TypeError) as exc:
        raise AuthError from exc
    user = session.get(User, user_id)
    if user is None or not user.is_active or session.get(RevokedToken, jti) is not None:
        raise AuthError
    return user, jti, datetime.fromtimestamp(claims["exp"], UTC)
