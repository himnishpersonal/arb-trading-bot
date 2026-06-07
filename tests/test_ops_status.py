"""Tests for operational status helpers."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from arb_bot.db import repository
from arb_bot.enums import Direction, MarketStatus, OpportunityStatus, Platform, PositionStatus
from arb_bot.ops import collect_status_snapshot, write_service_heartbeat


def _iso(day: int, hour: int = 12) -> str:
    """Return a stable UTC ISO timestamp."""
    return datetime(2026, 5, day, hour, tzinfo=UTC).isoformat()


async def _seed_status_data(session: AsyncSession) -> None:
    """Seed representative bot state."""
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
    poly_quote = await repository.insert_quote(
        session,
        poly_market.id,
        captured_at=_iso(22),
        yes_bid=None,
        yes_ask=0.4,
        no_bid=None,
        no_ask=0.5,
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
        yes_ask=0.5,
        no_bid=None,
        no_ask=0.5,
        yes_bid_size=None,
        yes_ask_size=100,
        no_bid_size=None,
        no_ask_size=100,
        last_trade_price=None,
        volume_24h=None,
        open_interest=None,
    )
    match = await repository.upsert_match(session, poly_market.id, kalshi_market.id, 0.99, None)
    match = await repository.confirm_match(session, match.id)
    opportunity = await repository.insert_opportunity(
        session,
        market_match_id=match.id,
        poly_quote_id=poly_quote.id,
        kalshi_quote_id=kalshi_quote.id,
        detected_at=_iso(22),
        direction=Direction.POLY_YES_KALSHI_NO,
        gross_cost=0.9,
        gross_spread=0.1,
        estimated_fees=0.0,
        estimated_slippage=0.02,
        net_edge=0.08,
        recommended_size=10,
        status=OpportunityStatus.DETECTED,
        rejection_reason=None,
    )
    batch = await repository.insert_execution_batch(session, opportunity.id, "batch-1", 10)
    await repository.open_position(
        session,
        batch.id,
        match.id,
        direction=Direction.POLY_YES_KALSHI_NO,
        contracts=10,
        entry_cost=9.0,
        max_payout=10.0,
        status=PositionStatus.OPEN,
        opened_at=_iso(22),
        closed_at=None,
        realized_pnl=None,
    )


async def test_collect_status_snapshot_counts_core_state(db_session: AsyncSession) -> None:
    """Status snapshot reports core table and lifecycle counts."""
    await _seed_status_data(db_session)

    snapshot = await collect_status_snapshot(db_session)

    assert snapshot.venues == 2
    assert snapshot.markets == 2
    assert snapshot.quotes == 2
    assert snapshot.confirmed_matches == 1
    assert snapshot.detected_opportunities == 1
    assert snapshot.open_positions == 1
    assert snapshot.total_exposure == 9.0
    assert snapshot.to_dict()["venues"] == 2


async def test_write_service_heartbeat_persists_row(db_session: AsyncSession) -> None:
    """Heartbeat helper writes and commits a heartbeat row."""
    heartbeat = await write_service_heartbeat(db_session, "scanner", "ok", "alive")

    assert heartbeat.service_name == "scanner"
    assert heartbeat.status == "ok"
    assert heartbeat.message == "alive"
    assert heartbeat.id is not None
