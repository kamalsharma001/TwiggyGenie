"""Order status simulator. Runs standalone (`python -m app.simulator`) or in-process on free-tier API hosts."""
import asyncio
import logging
import time
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.session import get_engine
from app.services.commerce import tick

log = logging.getLogger("twiggy.simulator")


def run_once(settings: Settings) -> int:
    """Execute one idempotent simulator tick against PostgreSQL (safe with skip_locked)."""
    if settings.database_url is None:
        return 0
    engine = get_engine(settings.database_url.get_secret_value())
    with Session(engine) as session, session.begin():
        return tick(session, settings, datetime.now(UTC))


async def in_process_loop(settings: Settings, stop: asyncio.Event) -> None:
    """Free-tier in-process simulator loop started by FastAPI lifespan when enabled."""
    interval = max(1, int(settings.simulator_poll_seconds))
    log.info("in-process simulator started (poll=%ss, step=%ss)", interval, settings.simulator_interval_seconds)
    while not stop.is_set():
        try:
            moved = await asyncio.to_thread(run_once, settings)
            if moved:
                log.info("in-process simulator advanced %d order(s)", moved)
        except Exception as exc:  # noqa: BLE001 - never crash the API service
            log.warning("in-process simulator tick failed: %s", type(exc).__name__)
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except TimeoutError:
            pass
    log.info("in-process simulator stopped")


def main() -> None:
    settings = get_settings()
    if settings.database_url is None:
        raise SystemExit("DATABASE_URL is not set")
    while True:
        try:
            run_once(settings)
        except Exception:  # noqa: BLE001 - keep the worker alive
            log.exception("simulator tick failed")
        time.sleep(1)


if __name__ == "__main__":
    main()
