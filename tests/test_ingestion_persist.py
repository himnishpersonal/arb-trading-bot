"""Tests for normalized ingestion persistence mapping."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from arb_bot.db.models import Market, MarketQuote, Venue
from arb_bot.enums import MarketStatus, Platform
from arb_bot.ingestion.persist import persist_market, persist_market_and_quote, persist_quote
from arb_bot.schemas.market import NormalizedMarket, NormalizedQuote


def _iso(day: int, hour: int = 12) -> str:
    """Return a stable UTC ISO timestamp."""
    return datetime(2026, 5, day, hour, tzinfo=UTC).isoformat()


def _market(platform: Platform, external_market_id: str = "market-1", title: str = "Will it rain?") -> NormalizedMarket:
    """Build a normalized market."""
    return NormalizedMarket(
        platform=platform,
        external_market_id=external_market_id,
        event_id="event-1",
        title=title,
        subtitle=None,
        rules_text="Settles yes if it rains.",
        category="weather",
        close_time=_iso(30),
        status=MarketStatus.OPEN,
        last_seen_at=_iso(22),
    )


def _quote(platform: Platform, external_market_id: str = "market-1") -> NormalizedQuote:
    """Build a normalized quote."""
    return NormalizedQuote(
        platform=platform,
        external_market_id=external_market_id,
        captured_at=_iso(22),
        yes_bid=0.4,
        yes_ask=0.42,
        no_bid=0.57,
        no_ask=0.6,
        yes_bid_size=10,
        yes_ask_size=12,
        no_bid_size=8,
        no_ask_size=7,
        last_trade_price=0.41,
        volume_24h=100.0,
        open_interest=250.0,
    )


async def test_persists_kalshi_market(db_session: AsyncSession) -> None:
    """Kalshi normalized markets persist into venues and markets."""
    market = await persist_market(db_session, _market(Platform.KALSHI, "KXTEST"))

    assert market.external_market_id == "KXTEST"
    result = await db_session.execute(select(Venue).where(Venue.id == market.venue_id))
    assert result.scalar_one().code == Platform.KALSHI


async def test_persists_polymarket_market(db_session: AsyncSession) -> None:
    """Polymarket normalized markets persist into venues and markets."""
    market = await persist_market(db_session, _market(Platform.POLYMARKET, "0xcondition"))

    assert market.external_market_id == "0xcondition"
    result = await db_session.execute(select(Venue).where(Venue.id == market.venue_id))
    assert result.scalar_one().code == Platform.POLYMARKET


async def test_persists_quote(db_session: AsyncSession) -> None:
    """Normalized quotes persist into market_quotes."""
    market = await persist_market(db_session, _market(Platform.KALSHI, "KXTEST"))
    quote = await persist_quote(db_session, market.id, _quote(Platform.KALSHI, "KXTEST"))

    assert quote.market_id == market.id
    assert quote.yes_bid == 0.4
    assert quote.no_ask == 0.6


async def test_persist_market_and_quote(db_session: AsyncSession) -> None:
    """Market and quote can be persisted in one call."""
    market, quote = await persist_market_and_quote(
        db_session,
        _market(Platform.POLYMARKET, "0xcondition"),
        _quote(Platform.POLYMARKET, "0xcondition"),
    )

    assert market.external_market_id == "0xcondition"
    assert quote is not None
    assert quote.market_id == market.id


async def test_repeated_market_persistence_updates_instead_of_duplicates(db_session: AsyncSession) -> None:
    """Market upserts reuse the venue/external ID row."""
    first = await persist_market(db_session, _market(Platform.KALSHI, "KXTEST", title="Old title"))
    second = await persist_market(db_session, _market(Platform.KALSHI, "KXTEST", title="New title"))

    count_result = await db_session.execute(select(func.count()).select_from(Market))
    quote_count_result = await db_session.execute(select(func.count()).select_from(MarketQuote))
    assert second.id == first.id
    assert second.title == "New title"
    assert count_result.scalar_one() == 1
    assert quote_count_result.scalar_one() == 0
