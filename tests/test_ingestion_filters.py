"""Tests for ingestion quality filters."""

from __future__ import annotations

from datetime import UTC, datetime

from arb_bot.enums import MarketStatus, Platform
from arb_bot.ingestion.filters import is_ingestable_market, is_ingestable_quote
from arb_bot.schemas.market import NormalizedMarket, NormalizedQuote


def _iso(day: int) -> str:
    """Return a stable UTC ISO timestamp."""
    return datetime(2026, 5, day, tzinfo=UTC).isoformat()


def _market(**overrides: object) -> NormalizedMarket:
    """Build a valid normalized market with optional overrides."""
    values = {
        "platform": Platform.KALSHI,
        "external_market_id": "KXTEST",
        "title": "Will it rain?",
        "close_time": _iso(30),
        "status": MarketStatus.OPEN,
        "last_seen_at": _iso(22),
    }
    values.update(overrides)
    return NormalizedMarket(**values)


def _quote(**overrides: object) -> NormalizedQuote:
    """Build a normalized quote with optional overrides."""
    values = {
        "platform": Platform.KALSHI,
        "external_market_id": "KXTEST",
        "captured_at": _iso(22),
        "yes_bid": 0.4,
    }
    values.update(overrides)
    return NormalizedQuote(**values)


def test_open_valid_market_passes() -> None:
    """Open markets with required identifiers are ingestable."""
    assert is_ingestable_market(_market()) is True


def test_closed_inactive_and_settled_markets_fail() -> None:
    """Non-open market statuses are not ingestable."""
    assert is_ingestable_market(_market(status=MarketStatus.CLOSED)) is False
    assert is_ingestable_market(_market(status=MarketStatus.INACTIVE)) is False
    assert is_ingestable_market(_market(status=MarketStatus.SETTLED)) is False


def test_market_missing_required_identity_fields_fails() -> None:
    """Markets need an external ID, title, and close time."""
    assert is_ingestable_market(_market(external_market_id="")) is False
    assert is_ingestable_market(_market(title="")) is False
    assert is_ingestable_market(_market(close_time="")) is False


def test_quote_with_valid_prices_passes() -> None:
    """A quote with any usable top-of-book price is ingestable."""
    assert is_ingestable_quote(_quote()) is True
    assert is_ingestable_quote(_quote(yes_bid=None, no_ask=0.6)) is True


def test_quote_with_no_bid_or_ask_prices_fails() -> None:
    """Quotes without YES or NO bid/ask prices are rejected."""
    assert (
        is_ingestable_quote(
            _quote(yes_bid=None, yes_ask=None, no_bid=None, no_ask=None),
        )
        is False
    )
