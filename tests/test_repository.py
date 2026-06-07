"""Tests for async repository helpers."""

from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from arb_bot.db import repository
from arb_bot.db.models import BotHeartbeat
from arb_bot.enums import (
    Direction,
    ExecutionBatchState,
    MarketStatus,
    OpportunityStatus,
    OrderStatus,
    OrderType,
    Platform,
    PositionStatus,
    Side,
)


def _iso(day: int, hour: int = 12) -> str:
    """Return a stable UTC ISO timestamp for test records."""
    return datetime(2026, 5, day, hour, tzinfo=UTC).isoformat()


async def _seed_markets(session: AsyncSession) -> tuple[int, int, int]:
    """Create venues and one market on each venue."""
    poly = await repository.upsert_venue(session, Platform.POLYMARKET, "Polymarket")
    kalshi = await repository.upsert_venue(session, Platform.KALSHI, "Kalshi")
    poly_market = await repository.upsert_market(
        session,
        poly.id,
        "poly-market-1",
        event_id="event-1",
        title="Will Team A win?",
        subtitle=None,
        rules_text="Settles yes if Team A wins.",
        outcome_yes_label="YES",
        outcome_no_label="NO",
        category="sports",
        close_time=_iso(30),
        resolve_time=None,
        status=MarketStatus.OPEN,
        last_seen_at=_iso(21),
    )
    kalshi_market = await repository.upsert_market(
        session,
        kalshi.id,
        "kalshi-market-1",
        event_id="event-1",
        title="Team A to win?",
        subtitle=None,
        rules_text="Settles yes if Team A wins.",
        outcome_yes_label="YES",
        outcome_no_label="NO",
        category="sports",
        close_time=_iso(30),
        resolve_time=None,
        status=MarketStatus.OPEN,
        last_seen_at=_iso(21),
    )

    return poly.id, poly_market.id, kalshi_market.id


async def test_create_all_tables(db_session: AsyncSession) -> None:
    """The test database can create every mapped table."""
    result = await db_session.execute(select(BotHeartbeat))

    assert result.scalars().all() == []


async def test_repository_happy_path(db_session: AsyncSession) -> None:
    """Repository helpers support the core Phase 1 persistence workflow."""
    venue_id, poly_market_id, kalshi_market_id = await _seed_markets(db_session)

    updated_venue = await repository.upsert_venue(db_session, Platform.POLYMARKET, "Polymarket Updated")
    assert updated_venue.name == "Polymarket Updated"

    poly_quote = await repository.insert_quote(
        db_session,
        poly_market_id,
        captured_at=_iso(21),
        yes_bid=0.41,
        yes_ask=0.42,
        no_bid=0.58,
        no_ask=0.59,
        yes_bid_size=100,
        yes_ask_size=90,
        no_bid_size=80,
        no_ask_size=70,
        last_trade_price=0.42,
        volume_24h=1000.0,
        open_interest=2500.0,
    )
    kalshi_quote = await repository.insert_quote(
        db_session,
        kalshi_market_id,
        captured_at=_iso(21),
        yes_bid=0.50,
        yes_ask=0.51,
        no_bid=0.48,
        no_ask=0.49,
        yes_bid_size=100,
        yes_ask_size=90,
        no_bid_size=80,
        no_ask_size=70,
        last_trade_price=0.51,
        volume_24h=500.0,
        open_interest=1200.0,
    )

    match = await repository.upsert_match(db_session, poly_market_id, kalshi_market_id, 0.94, 0.88)
    confirmed_match = await repository.confirm_match(db_session, match.id)
    assert confirmed_match.match_status == "confirmed" or confirmed_match.match_status.name == "CONFIRMED"

    opportunity = await repository.insert_opportunity(
        db_session,
        market_match_id=match.id,
        poly_quote_id=poly_quote.id,
        kalshi_quote_id=kalshi_quote.id,
        detected_at=_iso(21),
        direction=Direction.POLY_YES_KALSHI_NO,
        gross_cost=0.91,
        gross_spread=0.09,
        estimated_fees=0.01,
        estimated_slippage=0.005,
        net_edge=0.075,
        recommended_size=10,
        status=OpportunityStatus.DETECTED,
        rejection_reason=None,
    )
    submitted = await repository.update_opportunity_status(
        db_session,
        opportunity.id,
        OpportunityStatus.SUBMITTED,
        None,
    )
    assert submitted.status == OpportunityStatus.SUBMITTED

    batch = await repository.insert_execution_batch(db_session, opportunity.id, "batch-1", 10)
    batch = await repository.update_batch_state(
        db_session,
        batch.id,
        ExecutionBatchState.SUBMITTING,
        filled_contracts=1,
    )
    assert batch.state == ExecutionBatchState.SUBMITTING

    order = await repository.insert_order(
        db_session,
        batch.id,
        venue_id,
        poly_market_id,
        "client-order-1",
        side=Side.BUY_YES,
        order_type=OrderType.LIMIT,
        price=0.42,
        quantity=10,
        filled_quantity=0,
        avg_fill_price=None,
        status=OrderStatus.CREATED,
        submitted_at=None,
    )
    order = await repository.update_order(
        db_session,
        order.id,
        external_order_id="external-order-1",
        status=OrderStatus.FILLED,
        filled_quantity=10,
        avg_fill_price=0.42,
    )
    assert order.status == OrderStatus.FILLED

    fill = await repository.insert_fill(
        db_session,
        order.id,
        external_fill_id="fill-1",
        fill_time=_iso(21),
        price=0.42,
        quantity=10,
        fee=0.01,
        liquidity_role="taker",
    )
    assert fill.order_id == order.id

    position = await repository.open_position(
        db_session,
        batch.id,
        match.id,
        direction=Direction.POLY_YES_KALSHI_NO,
        contracts=10,
        entry_cost=9.1,
        max_payout=10.0,
        status=PositionStatus.OPEN,
        opened_at=_iso(21),
        closed_at=None,
        realized_pnl=None,
    )
    assert [open_position.id for open_position in await repository.get_open_positions(db_session)] == [position.id]
    assert [confirmed.id for confirmed in await repository.get_confirmed_matches(db_session)] == [match.id]
    assert await repository.get_total_exposure(db_session) == 9.1

    position.realized_pnl = 0.9
    await repository.close_position(db_session, position.id, PositionStatus.SETTLED)
    assert await repository.get_daily_realized_pnl(db_session, datetime.now(UTC).date()) == 0.9
    assert await repository.get_daily_realized_pnl(db_session, date(2026, 5, 20)) == 0.0

    await repository.insert_pnl_snapshot(
        db_session,
        snapshot_time=_iso(21),
        realized_pnl=0.9,
        unrealized_pnl=0.0,
        fees_paid_total=0.01,
        gross_exposure=9.1,
        net_exposure=0.0,
    )
    balance = await repository.upsert_balance(
        db_session,
        venue_id,
        captured_at=_iso(21),
        cash_available=100.0,
        cash_reserved=5.0,
        position_value=9.1,
    )
    updated_balance = await repository.upsert_balance(
        db_session,
        venue_id,
        captured_at=_iso(22),
        cash_available=101.0,
        cash_reserved=0.0,
        position_value=0.0,
    )
    assert updated_balance.id == balance.id
    assert updated_balance.cash_available == 101.0

    heartbeat = await repository.write_heartbeat(db_session, "trade_loop", "ok", "alive")
    assert heartbeat.service_name == "trade_loop"
