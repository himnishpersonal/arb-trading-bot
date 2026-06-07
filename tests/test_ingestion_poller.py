"""Tests for one-shot ingestion pollers."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from arb_bot.db.models import Market, MarketQuote, Venue
from arb_bot.enums import MarketStatus, Platform
from arb_bot.ingestion.poller import (
    poll_all_once,
    poll_all_scoped_once,
    poll_kalshi_fixed_once,
    poll_kalshi_once,
    poll_polymarket_fixed_once,
    poll_polymarket_once,
)
from arb_bot.schemas.market import NormalizedMarket, NormalizedQuote


def _iso(day: int) -> str:
    """Return a stable UTC ISO timestamp."""
    return datetime(2026, 5, day, tzinfo=UTC).isoformat()


def _market(platform: Platform, external_market_id: str, raw: dict[str, Any] | None = None) -> NormalizedMarket:
    """Build a valid normalized market."""
    return NormalizedMarket(
        platform=platform,
        external_market_id=external_market_id,
        event_id="event-1",
        title=f"Market {external_market_id}",
        close_time=_iso(30),
        status=MarketStatus.OPEN,
        last_seen_at=_iso(22),
        raw=raw or {},
    )


def _quote(platform: Platform, external_market_id: str) -> NormalizedQuote:
    """Build a valid normalized quote."""
    return NormalizedQuote(
        platform=platform,
        external_market_id=external_market_id,
        captured_at=_iso(22),
        yes_bid=0.4,
        yes_ask=0.42,
        no_bid=0.57,
        no_ask=0.6,
    )


class FakeKalshiClient:
    """Async fake Kalshi client for poller tests."""

    async def get_normalized_markets(self, status: str | None = "open", limit: int = 100) -> list[NormalizedMarket]:
        """Return fake normalized markets."""
        return [_market(Platform.KALSHI, "KXTEST-1"), _market(Platform.KALSHI, "KXTEST-2")]

    async def get_normalized_market(self, ticker: str) -> NormalizedMarket:
        """Return one fake normalized market."""
        return _market(Platform.KALSHI, ticker)

    async def get_normalized_quote(self, ticker: str) -> NormalizedQuote:
        """Return a fake quote for the ticker."""
        return _quote(Platform.KALSHI, ticker)


class FakePolymarketClient:
    """Sync fake Polymarket client for poller tests."""

    def get_markets(self) -> dict[str, object]:
        """Return fake raw markets."""
        return {
            "data": [
                {
                    "condition_id": "0x1",
                    "question": "Market 0x1",
                    "end_date_iso": _iso(30),
                    "active": True,
                    "closed": False,
                    "accepting_orders": True,
                },
                {
                    "condition_id": "0x2",
                    "question": "Market 0x2",
                    "end_date_iso": _iso(30),
                    "active": True,
                    "closed": False,
                    "accepting_orders": True,
                },
            ],
        }

    def get_normalized_quote(self, raw_market: dict[str, Any]) -> NormalizedQuote:
        """Return a fake quote for a raw market."""
        return _quote(Platform.POLYMARKET, str(raw_market["condition_id"]))

    def get_normalized_market(self, condition_id: str) -> NormalizedMarket:
        """Return one fake normalized market."""
        return _market(
            Platform.POLYMARKET,
            condition_id,
            raw={
                "condition_id": condition_id,
                "question": f"Market {condition_id}",
                "end_date_iso": _iso(30),
                "active": True,
                "closed": False,
                "accepting_orders": True,
            },
        )


class PaginatedPolymarketClient:
    """Fake Polymarket client with closed markets on the first page."""

    def get_markets(self, next_cursor: str | None = None) -> dict[str, object]:
        """Return closed markets first, then open markets."""
        if next_cursor is None:
            return {
                "data": [
                    {
                        "condition_id": "0xclosed",
                        "question": "Closed market",
                        "end_date_iso": _iso(20),
                        "active": True,
                        "closed": True,
                        "accepting_orders": False,
                    },
                ],
                "next_cursor": "page-2",
            }
        return {
            "data": [
                {
                    "condition_id": "0xopen",
                    "question": "Open market",
                    "end_date_iso": _iso(30),
                    "active": True,
                    "closed": False,
                    "accepting_orders": True,
                },
            ],
            "next_cursor": "",
        }

    def get_normalized_quote(self, raw_market: dict[str, Any]) -> NormalizedQuote:
        """Return a fake quote for a raw market."""
        return _quote(Platform.POLYMARKET, str(raw_market["condition_id"]))


class BrokenKalshiClient:
    """Fake Kalshi client that fails on market fetch."""

    async def get_normalized_markets(self, status: str | None = "open", limit: int = 100) -> list[NormalizedMarket]:
        """Raise a fake upstream error."""
        raise RuntimeError("kalshi unavailable")


async def _counts(session: AsyncSession) -> tuple[int, int]:
    """Return persisted market and quote counts."""
    market_count = await session.execute(select(func.count()).select_from(Market))
    quote_count = await session.execute(select(func.count()).select_from(MarketQuote))
    return market_count.scalar_one(), quote_count.scalar_one()


async def _external_market_ids(session: AsyncSession, platform: Platform) -> list[str]:
    """Return persisted market external IDs for one platform."""
    rows = await session.execute(
        select(Market.external_market_id)
        .join(Venue, Market.venue_id == Venue.id)
        .where(Venue.code == platform),
    )
    return list(rows.scalars().all())


async def test_mocked_kalshi_client_persists_markets_and_quotes(db_session: AsyncSession) -> None:
    """Kalshi poller persists accepted market and quote snapshots."""
    result = await poll_kalshi_once(db_session, FakeKalshiClient(), limit=5)

    assert result.fetched == 2
    assert result.accepted == 2
    assert result.rejected == 0
    assert result.persisted == 2
    assert result.errors == 0
    assert await _counts(db_session) == (2, 2)


async def test_mocked_polymarket_client_persists_markets_and_quotes(db_session: AsyncSession) -> None:
    """Polymarket poller persists accepted market and quote snapshots."""
    result = await poll_polymarket_once(db_session, FakePolymarketClient(), limit=5)

    assert result.fetched == 2
    assert result.accepted == 2
    assert result.rejected == 0
    assert result.persisted == 2
    assert result.errors == 0
    assert await _counts(db_session) == (2, 2)


async def test_polymarket_poller_pages_past_closed_markets(db_session: AsyncSession) -> None:
    """Polymarket polling keeps paging until it finds ingestable markets."""
    result = await poll_polymarket_once(db_session, PaginatedPolymarketClient(), limit=1)

    assert result.fetched == 2
    assert result.accepted == 1
    assert result.rejected == 1
    assert result.persisted == 1
    assert await _counts(db_session) == (1, 1)


async def test_fixed_kalshi_poller_persists_only_configured_markets(db_session: AsyncSession) -> None:
    """Fixed Kalshi polling fetches only explicit tickers."""
    result = await poll_kalshi_fixed_once(db_session, FakeKalshiClient(), ["KXTEST-2"])

    assert result.fetched == 1
    assert result.persisted == 1
    assert await _external_market_ids(db_session, Platform.KALSHI) == ["KXTEST-2"]


async def test_fixed_polymarket_poller_persists_only_configured_markets(db_session: AsyncSession) -> None:
    """Fixed Polymarket polling fetches only explicit condition IDs."""
    client = FakePolymarketClient()

    result = await poll_polymarket_fixed_once(db_session, client, ["0x2"])

    assert result.fetched == 1
    assert result.persisted == 1
    assert await _external_market_ids(db_session, Platform.POLYMARKET) == ["0x2"]


async def test_fixed_scoped_polling_rejects_empty_scope(db_session: AsyncSession) -> None:
    """Fixed scoped polling fails clearly when no venue IDs are configured."""
    with pytest.raises(ValueError, match="TRADE_LOOP_SCOPE_MODE=fixed"):
        await poll_all_scoped_once(
            db_session,
            FakeKalshiClient(),
            FakePolymarketClient(),
            scope_mode="fixed",
        )


async def test_one_venue_failure_does_not_block_other_venue(db_session: AsyncSession) -> None:
    """Combined polling records one venue failure while the other completes."""
    results = await poll_all_once(db_session, BrokenKalshiClient(), FakePolymarketClient(), limit=5)

    assert results[Platform.KALSHI].errors == 1
    assert results[Platform.KALSHI].persisted == 0
    assert results[Platform.POLYMARKET].persisted == 2
    assert await _counts(db_session) == (2, 2)


async def test_result_counts_rejected_markets_and_bad_quotes(db_session: AsyncSession) -> None:
    """Poller counts market and quote filter rejections accurately."""
    class MixedKalshiClient:
        async def get_normalized_markets(self, status: str | None = "open", limit: int = 100) -> list[NormalizedMarket]:
            return [
                _market(Platform.KALSHI, "good"),
                _market(Platform.KALSHI, "closed").model_copy(update={"status": MarketStatus.CLOSED}),
                _market(Platform.KALSHI, "bad-quote"),
            ]

        async def get_normalized_quote(self, ticker: str) -> NormalizedQuote:
            if ticker == "bad-quote":
                return _quote(Platform.KALSHI, ticker).model_copy(
                    update={"yes_bid": None, "yes_ask": None, "no_bid": None, "no_ask": None},
                )
            return _quote(Platform.KALSHI, ticker)

    result = await poll_kalshi_once(db_session, MixedKalshiClient(), limit=10)

    assert result.fetched == 3
    assert result.accepted == 1
    assert result.rejected == 2
    assert result.persisted == 1
    assert result.errors == 0
    assert await _counts(db_session) == (1, 1)
