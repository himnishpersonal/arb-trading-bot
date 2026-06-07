"""Tests for FastAPI control layer."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from arb_bot.api.app import create_app
from arb_bot.db.base import Base
from arb_bot.runtime import SharedBotState


async def _patch_api_session(tmp_path: Path, monkeypatch: object) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'api.db'}", future=True)

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_foreign_keys(dbapi_connection: object, _: object) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys = ON")
        finally:
            cursor.close()

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    monkeypatch.setattr("arb_bot.api.routes.AsyncSessionLocal", async_sessionmaker(engine, expire_on_commit=False))


async def test_health_and_status_endpoints(tmp_path: Path, monkeypatch: object) -> None:
    """Health and status expose state and DB connectivity."""
    await _patch_api_session(tmp_path, monkeypatch)
    app = create_app(SharedBotState())

    with TestClient(app) as client:
        health = client.get("/health")
        status = client.get("/status")

    assert health.status_code == 200
    assert health.json()["db_ok"] is True
    assert status.status_code == 200
    assert status.json()["state"]["paused"] is False


async def test_pause_resume_and_breaker_reset(tmp_path: Path, monkeypatch: object) -> None:
    """Resume does not clear tripped breaker; reset requires confirmation."""
    await _patch_api_session(tmp_path, monkeypatch)
    state = SharedBotState()
    app = create_app(state)

    with TestClient(app) as client:
        assert client.post("/pause").json()["paused"] is True
        assert client.post("/resume").json()["paused"] is False
        await state.trip_breaker("test")
        blocked = client.post("/resume")
        rejected_reset = client.post("/breaker/reset", json={"confirm": False})
        accepted_reset = client.post("/breaker/reset", json={"confirm": True})

    assert blocked.status_code == 409
    assert rejected_reset.status_code == 400
    assert accepted_reset.status_code == 200
    assert accepted_reset.json()["breaker_tripped"] is False


async def test_metrics_endpoint(tmp_path: Path, monkeypatch: object) -> None:
    """Metrics endpoint returns Prometheus text."""
    await _patch_api_session(tmp_path, monkeypatch)
    app = create_app(SharedBotState())

    with TestClient(app) as client:
        response = client.get("/metrics")

    assert response.status_code == 200
    assert "arb_bot_cycles_total" in response.text
