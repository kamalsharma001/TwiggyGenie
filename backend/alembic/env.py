from alembic import context
from app import models  # noqa: F401
from app.core.config import get_settings
from app.db.session import Base, get_engine

url = get_settings().database_url
if url is None:
    raise SystemExit("DATABASE_URL is not set")
with get_engine(url.get_secret_value()).connect() as connection:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()
