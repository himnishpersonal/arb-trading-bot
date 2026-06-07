"""Tests for historical quote replay metrics."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from arb_bot.backtest import BacktestConfig, pair_quotes, run_backtest
from arb_bot.db import repository
from arb_bot.db.models import MarketQuote
from arb_bot.detection import DetectionConfig
from arb_bot.enums import Direction, MarketStatus, Platform


def _ts(seconds: int) -> str:
    return (datetime(2026, 5, 22, 12, 0, tzinfo=UTC) + timedelta(seconds=seconds)).isoformat()


def _config() -> BacktestConfig:
    return BacktestConfig(
        detection=DetectionConfig(
            min_gross_spread=0.065,
            min_net_edge=0.02,
            estimated_fees=0.0,
            estimated_slippage=0.02,
        ),
        quote_pair_tolerance_sec=5.0,
        max_position_notional=25.0,
        min_depth_contracts=25,
        cooldown_minutes=10.0,
    )


async def _seed_confirmed_match(session: AsyncSession) -> tuple[int, int]:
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
        close_time=_ts(1000),
        resolve_time=None,
        status=MarketStatus.OPEN,
        last_seen_at=_ts(0),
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
        close_time=_ts(1000),
        resolve_time=None,
        status=MarketStatus.OPEN,
        last_seen_at=_ts(0),
    )
    match = await repository.upsert_match(session, poly_market.id, kalshi_market.id, 0.99, None)
    await repository.confirm_match(session, match.id)
    return poly_market.id, kalshi_market.id


async def _quote(
    session: AsyncSession,
    market_id: int,
    captured_at: str,
    *,
    yes_ask: float | None,
    no_ask: float | None,
    yes_ask_size: int | None = 100,
    no_ask_size: int | None = 100,
) -> MarketQuote:
    return await repository.insert_quote(
        session,
        market_id,
        captured_at=captured_at,
        yes_bid=None,
        yes_ask=yes_ask,
        no_bid=None,
        no_ask=no_ask,
        yes_bid_size=None,
        yes_ask_size=yes_ask_size,
        no_bid_size=None,
        no_ask_size=no_ask_size,
        last_trade_price=None,
        volume_24h=None,
        open_interest=None,
    )


async def test_pair_quotes_uses_nearest_quote_inside_tolerance(db_session: AsyncSession) -> None:
    left_market_id, right_market_id = await _seed_confirmed_match(db_session)
    left = [
        await _quote(db_session, left_market_id, _ts(10), yes_ask=0.4, no_ask=0.7),
        await _quote(db_session, left_market_id, _ts(30), yes_ask=0.4, no_ask=0.7),
    ]
    right = [
        await _quote(db_session, right_market_id, _ts(8), yes_ask=0.7, no_ask=0.5),
        await _quote(db_session, right_market_id, _ts(40), yes_ask=0.7, no_ask=0.5),
    ]

    pairs = pair_quotes(left, right, tolerance_sec=5.0)

    assert [(poly.captured_at, kalshi.captured_at) for poly, kalshi in pairs] == [(_ts(10), _ts(8))]


async def test_backtest_reports_historical_opportunity_metrics(db_session: AsyncSession) -> None:
    poly_market_id, kalshi_market_id = await _seed_confirmed_match(db_session)
    await _quote(db_session, poly_market_id, _ts(10), yes_ask=0.4, no_ask=0.7)
    await _quote(db_session, kalshi_market_id, _ts(12), yes_ask=0.7, no_ask=0.5)
    await _quote(db_session, poly_market_id, _ts(20), yes_ask=0.7, no_ask=0.39)
    await _quote(db_session, kalshi_market_id, _ts(21), yes_ask=0.5, no_ask=0.7)

    report = await run_backtest(db_session, _config())

    assert report.confirmed_matches == 1
    assert report.matches_with_quotes == 1
    assert report.paired_quote_snapshots == 2
    assert report.opportunities_detected == 2
    assert report.paper_trades_executed == 2
    assert report.quote_snapshots_processed == 4
    assert report.simulated_net_pnl > 0
    assert report.roi_on_deployed_capital is not None
    assert report.capital_utilization is not None
    assert report.direction_counts[Direction.POLY_YES_KALSHI_NO.value] == 1
    assert report.direction_counts[Direction.POLY_NO_KALSHI_YES.value] == 1
    assert report.average_net_edge is not None
    assert report.average_net_edge > 0


async def test_backtest_simulates_pnl_with_depth_and_capital_limits(db_session: AsyncSession) -> None:
    poly_market_id, kalshi_market_id = await _seed_confirmed_match(db_session)
    await _quote(db_session, poly_market_id, _ts(10), yes_ask=0.4, no_ask=0.7, yes_ask_size=40)
    await _quote(db_session, kalshi_market_id, _ts(12), yes_ask=0.7, no_ask=0.5, no_ask_size=50)

    report = await run_backtest(db_session, _config())

    assert report.opportunities_detected == 1
    assert report.paper_trades_executed == 1
    assert report.simulated_net_pnl == 27 * (1.0 - 0.9 - 0.0 - 0.02)
    assert report.deployed_capital == 27 * 0.9
    assert report.roi_on_deployed_capital == report.simulated_net_pnl / report.deployed_capital


async def test_backtest_rejects_low_depth_and_cooldown_duplicate_trades(db_session: AsyncSession) -> None:
    poly_market_id, kalshi_market_id = await _seed_confirmed_match(db_session)
    await _quote(db_session, poly_market_id, _ts(10), yes_ask=0.4, no_ask=0.7, yes_ask_size=20)
    await _quote(db_session, kalshi_market_id, _ts(12), yes_ask=0.7, no_ask=0.5, no_ask_size=20)
    await _quote(db_session, poly_market_id, _ts(30), yes_ask=0.4, no_ask=0.7, yes_ask_size=100)
    await _quote(db_session, kalshi_market_id, _ts(31), yes_ask=0.7, no_ask=0.5, no_ask_size=100)
    await _quote(db_session, poly_market_id, _ts(40), yes_ask=0.4, no_ask=0.7, yes_ask_size=100)
    await _quote(db_session, kalshi_market_id, _ts(41), yes_ask=0.7, no_ask=0.5, no_ask_size=100)

    report = await run_backtest(db_session, _config())

    assert report.opportunities_detected == 3
    assert report.paper_trades_executed == 1
    assert report.rejection_counts == {"insufficient_depth": 1, "cooldown": 1}
