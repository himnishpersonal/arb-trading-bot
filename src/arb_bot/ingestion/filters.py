"""Quality filters for normalized market data ingestion."""

from __future__ import annotations

from arb_bot.enums import MarketStatus
from arb_bot.schemas.market import NormalizedMarket, NormalizedQuote


def is_ingestable_market(market: NormalizedMarket) -> bool:
    """Return whether a normalized market is suitable for persistence."""
    if market.status != MarketStatus.OPEN:
        return False
    if not market.external_market_id.strip():
        return False
    if not market.title.strip():
        return False
    return bool(market.close_time.strip())


def is_ingestable_quote(quote: NormalizedQuote) -> bool:
    """Return whether a normalized quote has usable top-of-book data."""
    prices = (quote.yes_bid, quote.yes_ask, quote.no_bid, quote.no_ask)
    return any(price is not None for price in prices)
