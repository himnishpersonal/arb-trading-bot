"""Tests for the read-only Polymarket client wrapper."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from arb_bot.clients.polymarket import (
    PolymarketClient,
    normalize_polymarket_market,
    normalize_polymarket_quote,
)
from arb_bot.config import Settings
from arb_bot.enums import MarketStatus, Platform
from arb_bot.exceptions import ApiError, ConfigError


@dataclass(frozen=True)
class Level:
    """Simple order book level matching py-clob-client object attributes."""

    price: str
    size: str


@dataclass(frozen=True)
class Book:
    """Simple order book object matching py-clob-client response attributes."""

    bids: list[Level]
    asks: list[Level]


class FakeSdkClient:
    """Minimal fake of py-clob-client for read-only wrapper tests."""

    def __init__(self) -> None:
        """Initialize fake response state."""
        self.markets_payload = {
            "data": [
                {
                    "condition_id": "0xcondition",
                    "market_slug": "will-it-rain",
                    "question": "Will it rain?",
                    "description": "Settles yes if it rains.",
                    "category": "weather",
                    "end_date_iso": "2026-05-30T00:00:00Z",
                    "active": True,
                    "closed": False,
                    "accepting_orders": True,
                    "tokens": [
                        {"token_id": "yes-token", "outcome": "YES"},
                        {"token_id": "no-token", "outcome": "NO"},
                    ],
                },
            ],
            "next_cursor": "",
        }
        self.books = {
            "yes-token": Book(
                bids=[Level("0.39", "5"), Level("0.40", "10")],
                asks=[Level("0.42", "12"), Level("0.44", "9")],
            ),
            "no-token": Book(
                bids=[Level("0.57", "8"), Level("0.56", "11")],
                asks=[Level("0.60", "7"), Level("0.62", "10")],
            ),
            "team-a-token": Book(
                bids=[Level("0.47", "25")],
                asks=[Level("0.49", "30")],
            ),
            "team-b-token": Book(
                bids=[Level("0.50", "20")],
                asks=[Level("0.52", "22")],
            ),
        }

    def get_markets(self, next_cursor: str | None = None) -> dict[str, object]:
        """Return fake markets payload."""
        return self.markets_payload

    def get_market(self, condition_id: str) -> dict[str, object]:
        """Return one fake market by condition ID."""
        assert condition_id == "0xcondition"
        return self.markets_payload["data"][0]

    def get_order_book(self, token_id: str) -> Book:
        """Return fake token order book."""
        return self.books[token_id]


def test_normalize_polymarket_market_maps_core_fields() -> None:
    """Polymarket market payloads normalize into internal market schema."""
    normalized = normalize_polymarket_market(
        {
            "condition_id": "0xcondition",
            "market_slug": "will-it-rain",
            "question": "Will it rain?",
            "description": "Settles yes if it rains.",
            "category": "weather",
            "end_date_iso": "2026-05-30T00:00:00Z",
            "active": True,
            "closed": False,
            "accepting_orders": True,
        },
        captured_at="2026-05-22T00:00:00+00:00",
    )

    assert normalized.platform == Platform.POLYMARKET
    assert normalized.external_market_id == "0xcondition"
    assert normalized.event_id == "will-it-rain"
    assert normalized.status == MarketStatus.OPEN
    assert normalized.rules_text == "Settles yes if it rains."


def test_normalize_polymarket_quote_uses_best_prices_and_sizes() -> None:
    """YES and NO token books normalize into top-of-book fields."""
    quote = normalize_polymarket_quote(
        {"condition_id": "0xcondition", "last_trade_price": "0.41", "volume_24hr": "100"},
        yes_book=Book(
            bids=[Level("0.38", "5"), Level("0.40", "10")],
            asks=[Level("0.42", "12"), Level("0.45", "9")],
        ),
        no_book=Book(
            bids=[Level("0.56", "5"), Level("0.57", "8")],
            asks=[Level("0.60", "7"), Level("0.61", "3")],
        ),
        captured_at="2026-05-22T00:00:00+00:00",
    )

    assert quote.yes_bid == 0.4
    assert quote.yes_bid_size == 10
    assert quote.yes_ask == 0.42
    assert quote.yes_ask_size == 12
    assert quote.no_bid == 0.57
    assert quote.no_bid_size == 8
    assert quote.no_ask == 0.6
    assert quote.no_ask_size == 7
    assert quote.last_trade_price == 0.41
    assert quote.volume_24h == 100.0


def test_polymarket_client_fetches_normalized_markets_and_quote() -> None:
    """Wrapper methods call the injected SDK and return normalized schemas."""
    client = PolymarketClient(
        settings=Settings(POLYMARKET_HOST="https://polymarket.test"),
        sdk_client=FakeSdkClient(),
    )

    markets = client.get_normalized_markets()
    market = client.get_normalized_market("0xcondition")
    quote = client.get_normalized_quote(client.get_markets()["data"][0])

    assert markets[0].external_market_id == "0xcondition"
    assert market.external_market_id == "0xcondition"
    assert quote.external_market_id == "0xcondition"
    assert quote.yes_ask == 0.42
    assert quote.no_ask == 0.6


def test_polymarket_client_requires_binary_yes_no_tokens() -> None:
    """Quote normalization fails clearly when token metadata is incomplete."""
    client = PolymarketClient(settings=Settings(), sdk_client=FakeSdkClient())

    with pytest.raises(ConfigError):
        client.get_normalized_quote({"condition_id": "0xcondition", "tokens": []})


def test_polymarket_client_supports_generic_binary_outcome_tokens() -> None:
    """Binary markets with non-YES/NO outcome labels still normalize by token slot."""
    client = PolymarketClient(settings=Settings(), sdk_client=FakeSdkClient())
    raw_market = {
        "condition_id": "0xgame",
        "question": "Team A vs Team B",
        "end_date_iso": "2026-05-30T00:00:00Z",
        "active": True,
        "closed": False,
        "accepting_orders": True,
        "tokens": [
            {"token_id": "team-a-token", "outcome": "Team A"},
            {"token_id": "team-b-token", "outcome": "Team B"},
        ],
    }

    market = normalize_polymarket_market(raw_market)
    quote = client.get_normalized_quote(raw_market)

    assert market.outcome_yes_label == "Team A"
    assert market.outcome_no_label == "Team B"
    assert quote.yes_ask == 0.49
    assert quote.no_ask == 0.52


def test_polymarket_client_maps_sdk_errors() -> None:
    """SDK exceptions are converted into structured API errors."""
    class BrokenSdk:
        """Fake SDK that fails on market fetch."""

        def get_markets(self) -> dict[str, object]:
            """Raise a fake SDK failure."""
            raise RuntimeError("sdk failed")

    client = PolymarketClient(settings=Settings(), sdk_client=BrokenSdk())

    with pytest.raises(ApiError) as exc_info:
        client.get_markets()

    assert exc_info.value.context["venue"] == Platform.POLYMARKET.value
    assert exc_info.value.context["error"] == "sdk failed"
