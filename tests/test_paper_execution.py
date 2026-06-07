"""Tests for paper execution."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from arb_bot.db import repository
from arb_bot.db.models import ExecutionBatch, Fill, Order, Position, PositionLeg
from arb_bot.enums import (
    Direction,
    ExecutionBatchState,
    MarketStatus,
    OpportunityStatus,
    OrderStatus,
    Platform,
    PositionStatus,
    Side,
)
from arb_bot.execution import execute_opportunity, execute_sized_opportunities


def _iso(day: int, hour: int = 12) -> str:
    """Return a stable UTC ISO timestamp."""
    return datetime(2026, 5, day, hour, tzinfo=UTC).isoformat()


async def _seed_sized_opportunity(
    session: AsyncSession,
    *,
    direction: Direction = Direction.POLY_YES_KALSHI_NO,
    recommended_size: int | None = 10,
    poly_yes_ask: float | None = 0.4,
    poly_no_ask: float | None = 0.5,
    kalshi_yes_ask: float | None = 0.5,
    kalshi_no_ask: float | None = 0.5,
) -> object:
    """Create one sized detected opportunity."""
    poly = await repository.upsert_venue(session, Platform.POLYMARKET, "Polymarket")
    kalshi = await repository.upsert_venue(session, Platform.KALSHI, "Kalshi")
    poly_market = await repository.upsert_market(
        session,
        poly.id,
        "poly-1",
        event_id="event-1",
        title="Will it rain?",
        subtitle=None,
        rules_text=None,
        outcome_yes_label="YES",
        outcome_no_label="NO",
        category="weather",
        close_time=_iso(30),
        resolve_time=None,
        status=MarketStatus.OPEN,
        last_seen_at=_iso(22),
    )
    kalshi_market = await repository.upsert_market(
        session,
        kalshi.id,
        "kalshi-1",
        event_id="event-1",
        title="Will it rain?",
        subtitle=None,
        rules_text=None,
        outcome_yes_label="YES",
        outcome_no_label="NO",
        category="weather",
        close_time=_iso(30),
        resolve_time=None,
        status=MarketStatus.OPEN,
        last_seen_at=_iso(22),
    )
    match = await repository.upsert_match(session, poly_market.id, kalshi_market.id, 0.99, None)
    match = await repository.confirm_match(session, match.id)
    poly_quote = await repository.insert_quote(
        session,
        poly_market.id,
        captured_at=_iso(22),
        yes_bid=None,
        yes_ask=poly_yes_ask,
        no_bid=None,
        no_ask=poly_no_ask,
        yes_bid_size=None,
        yes_ask_size=100,
        no_bid_size=None,
        no_ask_size=100,
        last_trade_price=None,
        volume_24h=None,
        open_interest=None,
    )
    kalshi_quote = await repository.insert_quote(
        session,
        kalshi_market.id,
        captured_at=_iso(22),
        yes_bid=None,
        yes_ask=kalshi_yes_ask,
        no_bid=None,
        no_ask=kalshi_no_ask,
        yes_bid_size=None,
        yes_ask_size=100,
        no_bid_size=None,
        no_ask_size=100,
        last_trade_price=None,
        volume_24h=None,
        open_interest=None,
    )
    return await repository.insert_opportunity(
        session,
        market_match_id=match.id,
        poly_quote_id=poly_quote.id,
        kalshi_quote_id=kalshi_quote.id,
        detected_at=_iso(22),
        direction=direction,
        gross_cost=0.9,
        gross_spread=0.1,
        estimated_fees=0.02,
        estimated_slippage=0.02,
        net_edge=0.06,
        recommended_size=recommended_size,
        status=OpportunityStatus.DETECTED,
        rejection_reason=None,
    )


async def test_execute_opportunity_creates_paper_records(db_session: AsyncSession) -> None:
    """Paper execution writes batch, orders, fills, position, and legs."""
    opportunity = await _seed_sized_opportunity(db_session)

    batch = await execute_opportunity(db_session, opportunity)
    await db_session.commit()

    assert batch is not None
    batch_row = await db_session.get(ExecutionBatch, batch.id)
    opportunity_row = await repository.get_detected_opportunities(db_session)
    order_count = await db_session.execute(select(func.count()).select_from(Order))
    fill_count = await db_session.execute(select(func.count()).select_from(Fill))
    position_count = await db_session.execute(select(func.count()).select_from(Position))
    leg_count = await db_session.execute(select(func.count()).select_from(PositionLeg))
    assert batch_row.state == ExecutionBatchState.HEDGED
    assert batch_row.filled_contracts == 10
    assert opportunity_row == []
    assert order_count.scalar_one() == 2
    assert fill_count.scalar_one() == 2
    assert position_count.scalar_one() == 1
    assert leg_count.scalar_one() == 2


async def test_paper_execution_uses_direction_specific_sides(db_session: AsyncSession) -> None:
    """POLY_NO_KALSHI_YES maps to the correct paper order sides."""
    opportunity = await _seed_sized_opportunity(db_session, direction=Direction.POLY_NO_KALSHI_YES)

    await execute_opportunity(db_session, opportunity)
    await db_session.commit()

    result = await db_session.execute(select(Order).order_by(Order.venue_id))
    orders = result.scalars().all()
    sides = {order.side for order in orders}
    assert sides == {Side.BUY_NO, Side.BUY_YES}
    assert all(order.status == OrderStatus.FILLED for order in orders)
    assert all(order.filled_quantity == 10 for order in orders)


async def test_execute_sized_opportunities_skips_unsized(db_session: AsyncSession) -> None:
    """Only opportunities with a positive recommendation are selected."""
    await _seed_sized_opportunity(db_session, recommended_size=None)

    result = await execute_sized_opportunities(db_session)

    assert result.evaluated == 0
    assert result.executed == 0
    assert result.skipped == 0


async def test_missing_execution_price_rejects_opportunity(db_session: AsyncSession) -> None:
    """Missing ask price rejects the opportunity instead of opening a position."""
    opportunity = await _seed_sized_opportunity(db_session, poly_yes_ask=None)

    batch = await execute_opportunity(db_session, opportunity)
    await db_session.commit()

    rejected = await repository.get_opportunity_review_rows(db_session, OpportunityStatus.REJECTED)
    position_count = await db_session.execute(select(func.count()).select_from(Position))
    assert batch is None
    assert rejected[0]["rejection_reason"] == "missing_execution_price"
    assert position_count.scalar_one() == 0


async def test_open_position_has_expected_cost_and_status(db_session: AsyncSession) -> None:
    """Paper position records track contracts, entry cost, payout, and status."""
    opportunity = await _seed_sized_opportunity(db_session)

    await execute_opportunity(db_session, opportunity)
    await db_session.commit()

    result = await db_session.execute(select(Position))
    position = result.scalar_one()
    assert position.contracts == 10
    assert position.entry_cost == 9.0
    assert position.max_payout == 10.0
    assert position.status == PositionStatus.OPEN
