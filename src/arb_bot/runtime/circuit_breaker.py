"""Pure circuit-breaker helpers operating on shared bot state."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from arb_bot.db import repository
from arb_bot.runtime.state import SharedBotState


async def record_cycle_success(state: SharedBotState) -> None:
    """Record a successful cycle."""
    await state.record_success()


async def record_cycle_failure(
    state: SharedBotState,
    max_failures: int,
    reason: str,
) -> None:
    """Record a failed cycle and trip the breaker if failures exceed the limit."""
    failures = await state.record_failure()
    if failures >= max_failures:
        await state.trip_breaker(f"consecutive_failures:{reason}")


async def trip_if_daily_loss_exceeded(
    state: SharedBotState,
    session: AsyncSession,
    daily_loss_limit: float,
) -> bool:
    """Trip breaker when today's realized PnL is below the allowed loss."""
    realized_pnl = await repository.get_daily_realized_pnl(session, datetime.now(UTC).date())
    if realized_pnl <= -daily_loss_limit:
        await state.trip_breaker("daily_loss_limit")
        return True
    return False
