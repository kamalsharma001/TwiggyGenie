import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Response

from app.core.config import Settings, get_settings
from app.db.session import ping

router = APIRouter(prefix="/health", tags=["health"])

@router.get("/live")
def live() -> dict[str, str]:
    return {"status": "ok"}

@router.get("/ready")
def ready(response: Response, settings: Annotated[Settings, Depends(get_settings)]) -> dict[str, str]:
    database = "not_configured"
    if settings.database_url:
        try:
            ping(settings.database_url.get_secret_value())
            database = "ok"
        except Exception as exc:  # noqa: BLE001 - never echo the URL or driver message
            logging.getLogger(__name__).warning("database check failed: %s", type(exc).__name__)
            database = "unavailable"
    if database != "ok":
        response.status_code = 503
    return {"status": "ok" if database == "ok" else "not_ready", "database": database}
