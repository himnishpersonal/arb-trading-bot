"""Tests for continuous runtime loop primitives."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from arb_bot.config import Settings
from arb_bot.db.base import Base
from arb_bot.db.models import BotCycleLog, Market, MarketMatch
from arb_bot.enums import MarketStatus, MatchStatus, Platform
from arb_bot.runtime import SharedBotState, TradeLoopRunner
from arb_bot.runtime.circuit_breaker import trip_if_daily_loss_exceeded
from arb_bot.schemas.market import NormalizedMarket, NormalizedQuote


def _iso(day: int) -> str:
    """Return a stable UTC ISO timestamp."""
    return datetime(2026, 5, day, tzinfo=UTC).isoformat()


async def _session_factory(tmp_path: Path) -> async_sessionmaker:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'runtime.db'}", future=True)

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_foreign_keys(dbapi_connection: object, _: object) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys = ON")
        finally:
            cursor.close()

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return async_sessionmaker(engine, expire_on_commit=False)


class FakeKalshiClient:
    async def get_normalized_market(self, ticker: str) -> NormalizedMarket:
        return NormalizedMarket(
            platform=Platform.KALSHI,
            external_market_id=ticker,
            title="Will it rain?",
            close_time=_iso(30),
            status=MarketStatus.OPEN,
            last_seen_at=_iso(22),
        )

    async def get_normalized_markets(self, status: str | None = "open", limit: int = 100) -> list[NormalizedMarket]:
        return [
            NormalizedMarket(
                platform=Platform.KALSHI,
                external_market_id="KXRAIN",
                title="Will it rain?",
                close_time=_iso(30),
                status=MarketStatus.OPEN,
                last_seen_at=_iso(22),
            ),
        ]

    async def get_normalized_quote(self, ticker: str) -> NormalizedQuote:
        return NormalizedQuote(
            platform=Platform.KALSHI,
            external_market_id=ticker,
            captured_at=_iso(22),
            yes_ask=0.5,
            no_ask=0.5,
        )


class FakePolymarketClient:
    def __init__(self) -> None:
        self.called = False

    def get_markets(self) -> dict[str, Any]:
        self.called = True
        return {
            "data": [
                {
                    "condition_id": "0xrain",
                    "question": "Will it rain?",
                    "end_date_iso": _iso(30),
                    "active": True,
                    "closed": False,
                    "accepting_orders": True,
                },
            ],
        }

    def get_normalized_quote(self, raw_market: dict[str, Any]) -> NormalizedQuote:
        return NormalizedQuote(
            platform=Platform.POLYMARKET,
            external_market_id=str(raw_market["condition_id"]),
            captured_at=_iso(22),
            yes_ask=0.4,
            no_ask=0.5,
        )

    def get_normalized_market(self, condition_id: str) -> NormalizedMarket:
        return NormalizedMarket(
            platform=Platform.POLYMARKET,
            external_market_id=condition_id,
            title="Will it rain?",
            close_time=_iso(30),
            status=MarketStatus.OPEN,
            last_seen_at=_iso(22),
            raw={
                "condition_id": condition_id,
                "question": "Will it rain?",
                "end_date_iso": _iso(30),
                "active": True,
                "closed": False,
                "accepting_orders": True,
            },
        )


async def test_run_once_persists_cycle_and_ingested_markets(tmp_path: Path) -> None:
    """One cycle runs the pipeline and writes cycle state."""
    session_factory = await _session_factory(tmp_path)
    state = SharedBotState()
    runner = TradeLoopRunner(
        state,
        settings=Settings(TRADE_LOOP_MARKET_LIMIT=5),
        session_factory=session_factory,
        kalshi_client=FakeKalshiClient(),
        polymarket_client=FakePolymarketClient(),
    )

    stats = await runner.run_once()

    async with session_factory() as session:
        market_count = await session.execute(select(Market))
        cycle_count = await session.execute(select(BotCycleLog))
    snapshot = await state.snapshot()
    assert stats.status == "ok"
    assert len(market_count.scalars().all()) == 2
    assert len(cycle_count.scalars().all()) == 1
    assert snapshot["consecutive_failures"] == 0


async def test_paused_run_once_skips_pipeline(tmp_path: Path) -> None:
    """Paused cycles skip venue polling but still write a cycle log."""
    session_factory = await _session_factory(tmp_path)
    state = SharedBotState()
    await state.pause()
    polymarket = FakePolymarketClient()
    runner = TradeLoopRunner(
        state,
        settings=Settings(),
        session_factory=session_factory,
        kalshi_client=FakeKalshiClient(),
        polymarket_client=polymarket,
    )

    stats = await runner.run_once()

    async with session_factory() as session:
        cycle_count = await session.execute(select(BotCycleLog))
    assert stats.status == "paused"
    assert polymarket.called is False
    assert len(cycle_count.scalars().all()) == 1


async def test_fixed_scope_run_once_does_not_call_polymarket_market_pages(tmp_path: Path) -> None:
    """Fixed scope uses configured IDs instead of broad Polymarket market pages."""
    session_factory = await _session_factory(tmp_path)
    state = SharedBotState()
    polymarket = FakePolymarketClient()
    runner = TradeLoopRunner(
        state,
        settings=Settings(
            TRADE_LOOP_SCOPE_MODE="fixed",
            POLYMARKET_MARKET_IDS="0xrain",
            KALSHI_MARKET_IDS="KXRAIN",
            TRADE_LOOP_MARKET_LIMIT=5,
        ),
        session_factory=session_factory,
        kalshi_client=FakeKalshiClient(),
        polymarket_client=polymarket,
    )

    stats = await runner.run_once()

    async with session_factory() as session:
        market_count = await session.execute(select(Market))
    assert stats.status == "ok"
    assert polymarket.called is False
    assert len(market_count.scalars().all()) == 2


async def test_fixed_scope_confirms_configured_match_pairs(tmp_path: Path) -> None:
    """Configured pairs become confirmed matches after fixed-scope ingestion."""
    session_factory = await _session_factory(tmp_path)
    state = SharedBotState()
    runner = TradeLoopRunner(
        state,
        settings=Settings(
            TRADE_LOOP_SCOPE_MODE="fixed",
            POLYMARKET_MARKET_IDS="0xrain",
            KALSHI_MARKET_IDS="KXRAIN",
            CONFIRMED_MATCH_PAIRS="0xrain=KXRAIN",
        ),
        session_factory=session_factory,
        kalshi_client=FakeKalshiClient(),
        polymarket_client=FakePolymarketClient(),
    )

    stats = await runner.run_once()

    async with session_factory() as session:
        matches = await session.execute(select(MarketMatch))
    match = matches.scalar_one()
    assert stats.status == "ok"
    assert stats.matches_persisted >= 1
    assert match.match_status == MatchStatus.CONFIRMED


async def test_consecutive_failure_trips_breaker(tmp_path: Path) -> None:
    """A failing pipeline trips the breaker when the threshold is reached."""
    session_factory = await _session_factory(tmp_path)
    state = SharedBotState()
    runner = TradeLoopRunner(
        state,
        settings=Settings(CIRCUIT_BREAKER_MAX_FAILURES=1),
        session_factory=session_factory,
        kalshi_client=FakeKalshiClient(),
        polymarket_client=FakePolymarketClient(),
    )

    async def _fail(_: object) -> dict[str, int]:
        raise RuntimeError("boom")

    runner._run_pipeline = _fail  # type: ignore[method-assign]

    stats = await runner.run_once()
    snapshot = await state.snapshot()

    assert stats.status == "error"
    assert snapshot["breaker_tripped"] is True
    assert snapshot["breaker_reason"] == "consecutive_failures:boom"


async def test_live_mode_fails_startup() -> None:
    """Live mode is not silently enabled."""
    state = SharedBotState()
    try:
        TradeLoopRunner(state, settings=Settings(LIVE_TRADING=True))
    except RuntimeError as exc:
        assert "LIVE_TRADING=true" in str(exc)
    else:
        raise AssertionError("expected live trading startup failure")


async def test_fixed_scope_requires_at_least_one_market_list() -> None:
    """Fixed mode startup fails clearly without configured market IDs."""
    state = SharedBotState()
    try:
        TradeLoopRunner(state, settings=Settings(TRADE_LOOP_SCOPE_MODE="fixed"))
    except RuntimeError as exc:
        assert "TRADE_LOOP_SCOPE_MODE=fixed" in str(exc)
    else:
        raise AssertionError("expected fixed scope startup failure")
