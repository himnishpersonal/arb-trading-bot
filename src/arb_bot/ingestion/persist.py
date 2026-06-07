"""Persistence mapping for normalized ingestion data."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from arb_bot.db import repository
from arb_bot.db.models import Market, MarketQuote
from arb_bot.enums import Platform
from arb_bot.schemas.market import NormalizedMarket, NormalizedQuote


_VENUE_NAMES: dict[Platform, str] = {
    Platform.POLYMARKET: "Polymarket",
    Platform.KALSHI: "Kalshi",
}


async def persist_market(session: AsyncSession, market: NormalizedMarket) -> Market:
    """Upsert a normalized market into the canonical markets table."""
    venue = await repository.upsert_venue(session, market.platform, _VENUE_NAMES[market.platform])
    return await repository.upsert_market(
        session,
        venue.id,
        market.external_market_id,
        event_id=market.event_id,
        title=market.title,
        subtitle=market.subtitle,
        rules_text=market.rules_text,
        outcome_yes_label=market.outcome_yes_label,
        outcome_no_label=market.outcome_no_label,
        category=market.category,
        close_time=market.close_time,
        resolve_time=market.resolve_time,
        status=market.status,
        last_seen_at=market.last_seen_at,
    )


async def persist_quote(session: AsyncSession, market_id: int, quote: NormalizedQuote) -> MarketQuote:
    """Insert a normalized quote snapshot for an existing market."""
    return await repository.insert_quote(
        session,
        market_id,
        captured_at=quote.captured_at,
        yes_bid=quote.yes_bid,
        yes_ask=quote.yes_ask,
        no_bid=quote.no_bid,
        no_ask=quote.no_ask,
        yes_bid_size=quote.yes_bid_size,
        yes_ask_size=quote.yes_ask_size,
        no_bid_size=quote.no_bid_size,
        no_ask_size=quote.no_ask_size,
        last_trade_price=quote.last_trade_price,
        volume_24h=quote.volume_24h,
        open_interest=quote.open_interest,
    )


async def persist_market_and_quote(
    session: AsyncSession,
    market: NormalizedMarket,
    quote: NormalizedQuote | None,
) -> tuple[Market, MarketQuote | None]:
    """Persist market metadata and, when present, its current quote snapshot."""
    persisted_market = await persist_market(session, market)
    if quote is None:
        return persisted_market, None
    persisted_quote = await persist_quote(session, persisted_market.id, quote)
    return persisted_market, persisted_quote
