"""Tests for opportunity sizing and risk gates."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from arb_bot.db import repository
from arb_bot.enums import (
    Direction,
    ExecutionBatchState,
    MarketStatus,
    OpportunityStatus,
    Platform,
    PositionStatus,
)
from arb_bot.risk import RiskConfig, evaluate_detected_opportunities, evaluate_opportunity


def _iso(day: int, hour: int = 12) -> str:
    """Return a stable UTC ISO timestamp."""
    return datetime(2026, 5, day, hour, tzinfo=UTC).isoformat()


def _risk_config(
    max_position_notional: float = 25.0,
    max_total_exposure: float = 200.0,
    max_concurrent_positions: int = 8,
    daily_loss_limit: float = 50.0,
    min_orderbook_depth_contracts: int = 25,
) -> RiskConfig:
    """Build a risk config."""
    return RiskConfig(
        max_position_notional=max_position_notional,
        max_total_exposure=max_total_exposure,
        max_concurrent_positions=max_concurrent_positions,
        daily_loss_limit=daily_loss_limit,
        min_orderbook_depth_contracts=min_orderbook_depth_contracts,
    )


async def _seed_opportunity(
    session: AsyncSession,
    *,
    direction: Direction = Direction.POLY_YES_KALSHI_NO,
    poly_yes_ask_size: int | None = 100,
    poly_no_ask_size: int | None = 100,
    kalshi_yes_ask_size: int | None = 100,
    kalshi_no_ask_size: int | None = 100,
    gross_cost: float = 0.9,
) -> tuple[object, object, object, object]:
    """Create one detected opportunity with quotes."""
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
        yes_ask=0.4,
        no_bid=None,
        no_ask=0.5,
        yes_bid_size=None,
        yes_ask_size=poly_yes_ask_size,
        no_bid_size=None,
        no_ask_size=poly_no_ask_size,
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
        yes_ask_size=kalshi_yes_ask_size,
        no_bid_size=None,
        no_ask_size=kalshi_no_ask_size,
        last_trade_price=None,
        volume_24h=None,
        open_interest=None,
    )
    opportunity = await repository.insert_opportunity(
        session,
        market_match_id=match.id,
        poly_quote_id=poly_quote.id,
        kalshi_quote_id=kalshi_quote.id,
        detected_at=_iso(22),
        direction=direction,
        gross_cost=gross_cost,
        gross_spread=0.1,
        estimated_fees=0.0,
        estimated_slippage=0.02,
        net_edge=0.08,
        recommended_size=None,
        status=OpportunityStatus.DETECTED,
        rejection_reason=None,
    )
    return opportunity, poly_market, kalshi_market, match


async def test_approves_detected_opportunity_with_size(db_session: AsyncSession) -> None:
    """A valid detected opportunity receives a recommended size."""
    opportunity, _, _, _ = await _seed_opportunity(db_session)

    decision = await evaluate_opportunity(db_session, opportunity, _risk_config())

    assert decision.approved is True
    assert decision.recommended_size == 27
    assert decision.reason is None


async def test_missing_depth_rejects_opportunity(db_session: AsyncSession) -> None:
    """Risk gate rejects opportunities without both ask sizes."""
    opportunity, _, _, _ = await _seed_opportunity(db_session, kalshi_no_ask_size=None)

    decision = await evaluate_opportunity(db_session, opportunity, _risk_config())

    assert decision.approved is False
    assert decision.reason == "missing_depth"


async def test_insufficient_depth_rejects_opportunity(db_session: AsyncSession) -> None:
    """Risk gate requires enough visible top-of-book depth."""
    opportunity, _, _, _ = await _seed_opportunity(db_session, kalshi_no_ask_size=10)

    decision = await evaluate_opportunity(db_session, opportunity, _risk_config())

    assert decision.approved is False
    assert decision.reason == "insufficient_depth"


async def test_total_exposure_caps_recommended_size(db_session: AsyncSession) -> None:
    """Existing exposure reduces available size."""
    opportunity, _, _, _ = await _seed_opportunity(db_session)

    decision = await evaluate_opportunity(
        db_session,
        opportunity,
        _risk_config(max_position_notional=25.0, max_total_exposure=5.0),
    )

    assert decision.approved is True
    assert decision.recommended_size == 5


async def test_no_exposure_capacity_rejects_opportunity(db_session: AsyncSession) -> None:
    """No remaining exposure budget rejects the opportunity."""
    opportunity, _, _, _ = await _seed_opportunity(db_session)

    decision = await evaluate_opportunity(
        db_session,
        opportunity,
        _risk_config(max_total_exposure=0.0),
    )

    assert decision.approved is False
    assert decision.reason == "no_exposure_capacity"


async def test_max_concurrent_positions_rejects_opportunity(db_session: AsyncSession) -> None:
    """Open position count is enforced before sizing."""
    opportunity, poly_market, _, match = await _seed_opportunity(db_session)
    batch = await repository.insert_execution_batch(db_session, opportunity.id, "batch-1", 1)
    await repository.update_batch_state(db_session, batch.id, ExecutionBatchState.FILLED)
    await repository.open_position(
        db_session,
        batch.id,
        match.id,
        direction=Direction.POLY_YES_KALSHI_NO,
        contracts=1,
        entry_cost=1.0,
        max_payout=1.0,
        status=PositionStatus.OPEN,
        opened_at=_iso(22),
        closed_at=None,
        realized_pnl=None,
    )
    assert poly_market.id

    decision = await evaluate_opportunity(
        db_session,
        opportunity,
        _risk_config(max_concurrent_positions=1),
    )

    assert decision.approved is False
    assert decision.reason == "max_concurrent_positions"


async def test_daily_loss_limit_rejects_opportunity(db_session: AsyncSession) -> None:
    """Daily realized loss limit rejects new opportunity sizing."""
    opportunity, _, _, match = await _seed_opportunity(db_session)
    batch = await repository.insert_execution_batch(db_session, opportunity.id, "batch-1", 1)
    position = await repository.open_position(
        db_session,
        batch.id,
        match.id,
        direction=Direction.POLY_YES_KALSHI_NO,
        contracts=1,
        entry_cost=1.0,
        max_payout=1.0,
        status=PositionStatus.OPEN,
        opened_at=_iso(22),
        closed_at=None,
        realized_pnl=-60.0,
    )
    await repository.close_position(db_session, position.id, PositionStatus.SETTLED)

    decision = await evaluate_opportunity(
        db_session,
        opportunity,
        _risk_config(daily_loss_limit=50.0),
        as_of=datetime.now(UTC).date(),
    )

    assert decision.approved is False
    assert decision.reason == "daily_loss_limit"


async def test_evaluate_detected_opportunities_persists_decisions(db_session: AsyncSession) -> None:
    """Batch evaluation writes recommendation or rejection back to opportunities."""
    await _seed_opportunity(db_session)
    await _seed_opportunity(db_session, kalshi_no_ask_size=10, gross_cost=0.91)

    result = await evaluate_detected_opportunities(db_session, _risk_config())
    rows = await repository.get_opportunity_review_rows(db_session, OpportunityStatus.DETECTED)
    rejected_rows = await repository.get_opportunity_review_rows(db_session, OpportunityStatus.REJECTED)

    assert result.evaluated == 2
    assert result.approved == 1
    assert result.rejected == 1
    assert rows[0]["recommended_size"] == 27
    assert rejected_rows[0]["rejection_reason"] == "insufficient_depth"
