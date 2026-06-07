"""Normalized market data schemas shared across venue clients."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from arb_bot.enums import MarketStatus, Platform


class NormalizedMarket(BaseModel):
    """Venue-neutral representation of a binary prediction market."""

    model_config = ConfigDict(frozen=True)

    platform: Platform
    external_market_id: str
    event_id: str | None = None
    title: str
    subtitle: str | None = None
    rules_text: str | None = None
    outcome_yes_label: str = "YES"
    outcome_no_label: str = "NO"
    category: str | None = None
    close_time: str
    resolve_time: str | None = None
    status: MarketStatus
    last_seen_at: str
    raw: dict[str, object] = Field(default_factory=dict)


class NormalizedQuote(BaseModel):
    """Venue-neutral top-of-book quote snapshot."""

    model_config = ConfigDict(frozen=True)

    platform: Platform
    external_market_id: str
    captured_at: str
    yes_bid: float | None = None
    yes_ask: float | None = None
    no_bid: float | None = None
    no_ask: float | None = None
    yes_bid_size: int | None = None
    yes_ask_size: int | None = None
    no_bid_size: int | None = None
    no_ask_size: int | None = None
    last_trade_price: float | None = None
    volume_24h: float | None = None
    open_interest: float | None = None
    raw: dict[str, object] = Field(default_factory=dict)
