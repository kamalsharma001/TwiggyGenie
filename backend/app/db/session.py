from functools import lru_cache

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Phase 2 models attach here."""

def normalize_url(url: str) -> str:
    """Hosted providers give postgresql://; select the psycopg 3 driver."""
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url

@lru_cache
def get_engine(url: str) -> Engine:
    return create_engine(normalize_url(url), pool_pre_ping=True, connect_args={"connect_timeout": 3})

def ping(url: str) -> None:
    with get_engine(url).connect() as conn:
        conn.execute(text("SELECT 1"))
