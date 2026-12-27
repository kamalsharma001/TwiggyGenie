"""Unit tests for the free-tier in-process order simulator."""
import asyncio
from typing import Any

import pytest

from app import simulator
from app.core.config import Settings


def test_in_process_loop_recovers_from_errors_and_stops_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    def fake_run_once(_settings: Settings) -> int:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("transient db error")
        return 1

    monkeypatch.setattr(simulator, "run_once", fake_run_once)
    settings = Settings(_env_file=None, simulator_poll_seconds=1)  # type: ignore[call-arg]

    async def go() -> None:
        stop = asyncio.Event()
        task = asyncio.create_task(simulator.in_process_loop(settings, stop))
        await asyncio.sleep(1.3)
        stop.set()
        await asyncio.wait_for(task, timeout=2.0)

    asyncio.run(go())
    assert calls >= 2


def test_run_once_returns_zero_without_database_url() -> None:
    settings: Any = Settings(_env_file=None, database_url=None)  # type: ignore[call-arg]
    assert simulator.run_once(settings) == 0
