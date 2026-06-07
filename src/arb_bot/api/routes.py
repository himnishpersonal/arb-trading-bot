"""FastAPI route registration."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import func, select, text

from arb_bot.api.metrics import metrics_response, set_portfolio_metrics, set_state_metrics
from arb_bot.db import repository
from arb_bot.db.engine import AsyncSessionLocal
from arb_bot.db.models import ExecutionBatch, Position
from arb_bot.enums import PositionStatus
from arb_bot.ops import collect_status_snapshot


class BreakerResetRequest(BaseModel):
    """Circuit breaker reset request body."""

    confirm: bool = False


def build_router() -> APIRouter:
    """Build API routes."""
    router = APIRouter()

    @router.get("/health")
    async def health(request: Request) -> dict[str, object]:
        state = await request.app.state.shared_bot_state.snapshot()
        db_ok = True
        db_error: str | None = None
        async with AsyncSessionLocal() as session:
            try:
                await session.execute(text("SELECT 1"))
            except Exception as exc:  # noqa: BLE001 - health should report DB failure.
                db_ok = False
                db_error = str(exc)
            latest_heartbeat = await repository.get_latest_heartbeat(session)
        return {
            "status": "ok" if db_ok else "degraded",
            "db_ok": db_ok,
            "db_error": db_error,
            "last_heartbeat": latest_heartbeat.created_at if latest_heartbeat else state["last_heartbeat"],
            "paused": state["paused"],
            "breaker_tripped": state["breaker_tripped"],
        }

    @router.get("/status")
    async def status(request: Request) -> dict[str, object]:
        state = await request.app.state.shared_bot_state.snapshot()
        async with AsyncSessionLocal() as session:
            snapshot = await collect_status_snapshot(session)
            positions = await repository.get_open_positions(session)
            latest_cycle = await repository.get_latest_cycle_log(session)
        set_state_metrics(bool(state["paused"]), bool(state["breaker_tripped"]))
        set_portfolio_metrics(snapshot.open_positions, snapshot.total_exposure, snapshot.daily_realized_pnl)
        return {
            "state": state,
            "database": snapshot.to_dict(),
            "latest_cycle": _cycle_to_dict(latest_cycle),
            "active_positions": [_position_to_dict(position) for position in positions],
        }

    @router.get("/pnl")
    async def pnl() -> dict[str, object]:
        today = datetime.now(UTC).date()
        async with AsyncSessionLocal() as session:
            realized_pnl = await repository.get_daily_realized_pnl(session, today)
            open_exposure = await repository.get_total_exposure(session)
            trade_count_result = await session.execute(select(func.count()).select_from(ExecutionBatch))
            closed_positions_result = await session.execute(
                select(Position).where(Position.status != PositionStatus.OPEN),
            )
        closed_positions = list(closed_positions_result.scalars().all())
        wins = sum(1 for position in closed_positions if (position.realized_pnl or 0.0) > 0.0)
        win_rate = wins / len(closed_positions) if closed_positions else 0.0
        return {
            "paper": {
                "daily_realized_pnl": realized_pnl,
                "open_exposure": open_exposure,
                "trade_count": trade_count_result.scalar_one(),
                "closed_positions": len(closed_positions),
                "win_rate": win_rate,
            },
            "live": {
                "enabled": False,
                "daily_realized_pnl": 0.0,
                "trade_count": 0,
                "win_rate": 0.0,
            },
        }

    @router.post("/pause")
    async def pause(request: Request) -> dict[str, object]:
        await request.app.state.shared_bot_state.pause()
        return await request.app.state.shared_bot_state.snapshot()

    @router.post("/resume")
    async def resume(request: Request) -> dict[str, object]:
        resumed = await request.app.state.shared_bot_state.resume()
        state = await request.app.state.shared_bot_state.snapshot()
        if not resumed:
            raise HTTPException(status_code=409, detail="circuit breaker is tripped; use /breaker/reset first")
        return state

    @router.post("/breaker/reset")
    async def breaker_reset(request: Request, body: BreakerResetRequest) -> dict[str, object]:
        if body.confirm is not True:
            raise HTTPException(status_code=400, detail='breaker reset requires {"confirm": true}')
        await request.app.state.shared_bot_state.reset_breaker()
        return await request.app.state.shared_bot_state.snapshot()

    @router.get("/metrics")
    async def metrics() -> Response:
        payload, content_type = metrics_response()
        return Response(content=payload, media_type=content_type)

    return router


def _position_to_dict(position: Position) -> dict[str, object]:
    return {
        "id": position.id,
        "market_match_id": position.market_match_id,
        "direction": position.direction.value,
        "contracts": position.contracts,
        "entry_cost": position.entry_cost,
        "max_payout": position.max_payout,
        "status": position.status.value,
        "opened_at": position.opened_at,
    }


def _cycle_to_dict(cycle: object | None) -> dict[str, object] | None:
    if cycle is None:
        return None
    return {
        "id": cycle.id,
        "cycle_started_at": cycle.cycle_started_at,
        "cycle_ended_at": cycle.cycle_ended_at,
        "duration_ms": cycle.duration_ms,
        "status": cycle.status,
        "paused": bool(cycle.paused),
        "breaker_tripped": bool(cycle.breaker_tripped),
        "consecutive_failures": cycle.consecutive_failures,
        "markets_persisted": cycle.markets_persisted,
        "matches_persisted": cycle.matches_persisted,
        "opportunities_persisted": cycle.opportunities_persisted,
        "opportunities_sized": cycle.opportunities_sized,
        "opportunities_executed": cycle.opportunities_executed,
        "error_message": cycle.error_message,
    }
