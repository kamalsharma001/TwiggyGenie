import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError
from starlette.routing import Route

from app.api.auth import router as auth_router
from app.api.commerce import router as commerce_router
from app.api.food_mood import router as food_mood_router
from app.api.genie import router as genie_router
from app.api.health import router
from app.api.meal_composer import router as meal_composer_router
from app.api.public_catalog import router as public_catalog_router
from app.auth.security import AuthNotConfigured
from app.core.config import get_settings
from app.mcp.server import lifespan as mcp_lifespan
from app.mcp.server import mcp_asgi
from app.services.commerce import CommerceError
from app.simulator import in_process_loop


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    settings.validate_production()
    stop_sim = asyncio.Event()
    sim_task: asyncio.Task[None] | None = None
    if settings.enable_in_process_simulator and settings.database_url is not None:
        sim_task = asyncio.create_task(in_process_loop(settings, stop_sim))
    try:
        async with mcp_lifespan():
            yield
    finally:
        if sim_task is not None:
            stop_sim.set()
            with suppress(asyncio.CancelledError):
                await sim_task

app = FastAPI(title="Twiggy Genie API", version="0.6.1", lifespan=lifespan)
app.router.routes.append(Route("/mcp", endpoint=mcp_asgi))  # exact path; all methods; own auth
_cors_origins = list(dict.fromkeys([
    get_settings().frontend_origin.rstrip("/"),
    "https://twiggy-platform.vercel.app",
    "http://localhost:5173",
]))
app.add_middleware(CORSMiddleware, allow_origins=_cors_origins,
                   allow_methods=["GET", "POST", "PATCH", "DELETE"], allow_headers=["*"])
app.include_router(router)
app.include_router(auth_router)

@app.exception_handler(RequestValidationError)
async def invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
    # Omit the submitted input so passwords are never echoed.
    errors = [{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
    return JSONResponse({"detail": errors}, status_code=422)

@app.exception_handler(AuthNotConfigured)
async def unconfigured(_: Request, __: AuthNotConfigured) -> JSONResponse:
    return JSONResponse({"detail": "authentication not configured"}, status_code=503)

app.include_router(commerce_router)
app.include_router(public_catalog_router)
app.include_router(genie_router)
app.include_router(meal_composer_router)
app.include_router(food_mood_router)

@app.exception_handler(OperationalError)
async def database_down(_: Request, __: OperationalError) -> JSONResponse:
    return JSONResponse({"error": {"code": "DATABASE_UNAVAILABLE"}}, status_code=503)

@app.exception_handler(CommerceError)
async def commerce_error(_: Request, exc: CommerceError) -> JSONResponse:
    return JSONResponse({"error": {"code": exc.code, **exc.extra}}, status_code=exc.status)
