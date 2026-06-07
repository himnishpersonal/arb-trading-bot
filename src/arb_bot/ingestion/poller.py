"""One-shot read-only ingestion pollers for supported venues."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from arb_bot.clients.polymarket import normalize_polymarket_market
from arb_bot.enums import Platform
from arb_bot.ingestion.filters import is_ingestable_market, is_ingestable_quote
from arb_bot.ingestion.persist import persist_market_and_quote
from arb_bot.schemas.market import NormalizedMarket, NormalizedQuote


@dataclass
class IngestionResult:
    """Summary counters for one ingestion pass."""

    fetched: int = 0
    accepted: int = 0
    rejected: int = 0
    persisted: int = 0
    errors: int = 0
    error_messages: list[str] = field(default_factory=list)

    def record_error(self, exc: Exception) -> None:
        """Record an exception without aborting the whole poll."""
        self.errors += 1
        self.error_messages.append(str(exc))


async def poll_kalshi_once(session: AsyncSession, client: Any, limit: int = 100) -> IngestionResult:
    """Fetch, filter, and persist one page of Kalshi markets and quotes."""
    result = IngestionResult()
    try:
        markets: list[NormalizedMarket] = await client.get_normalized_markets(status="open", limit=limit)
    except Exception as exc:  # noqa: BLE001 - pollers must isolate venue failures.
        result.record_error(exc)
        return result

    result.fetched = len(markets)
    for market in markets[:limit]:
        if not is_ingestable_market(market):
            result.rejected += 1
            continue

        quote: NormalizedQuote | None = None
        try:
            quote = await client.get_normalized_quote(market.external_market_id)
        except Exception as exc:  # noqa: BLE001 - skip this market's quote and continue.
            result.record_error(exc)

        if quote is not None and not is_ingestable_quote(quote):
            result.rejected += 1
            continue

        await persist_market_and_quote(session, market, quote)
        result.accepted += 1
        result.persisted += 1

    await session.commit()
    return result


async def poll_kalshi_fixed_once(session: AsyncSession, client: Any, tickers: list[str]) -> IngestionResult:
    """Fetch, filter, and persist configured Kalshi markets and quotes."""
    result = IngestionResult()
    for ticker in tickers:
        try:
            market: NormalizedMarket = await client.get_normalized_market(ticker)
            result.fetched += 1
        except Exception as exc:  # noqa: BLE001 - skip this configured market and continue.
            result.record_error(exc)
            continue

        if not is_ingestable_market(market):
            result.rejected += 1
            continue

        quote: NormalizedQuote | None = None
        try:
            quote = await client.get_normalized_quote(ticker)
        except Exception as exc:  # noqa: BLE001 - skip this market's quote and continue.
            result.record_error(exc)

        if quote is not None and not is_ingestable_quote(quote):
            result.rejected += 1
            continue

        await persist_market_and_quote(session, market, quote)
        result.accepted += 1
        result.persisted += 1

    await session.commit()
    return result


async def poll_polymarket_once(session: AsyncSession, client: Any, limit: int = 100) -> IngestionResult:
    """Fetch, filter, and persist one page of Polymarket markets and quotes."""
    result = IngestionResult()
    next_cursor: str | None = None
    seen_cursors: set[str] = set()
    max_pages = 10

    for _ in range(max_pages):
        try:
            if next_cursor is None:
                payload = await asyncio.to_thread(client.get_markets)
            else:
                payload = await asyncio.to_thread(client.get_markets, next_cursor)
        except Exception as exc:  # noqa: BLE001 - pollers must isolate venue failures.
            result.record_error(exc)
            return result

        raw_markets = _extract_polymarket_markets(payload)
        result.fetched += len(raw_markets)
        for raw_market in raw_markets:
            market = normalize_polymarket_market(raw_market)
            if not is_ingestable_market(market):
                result.rejected += 1
                continue

            quote: NormalizedQuote | None = None
            try:
                quote = await asyncio.to_thread(client.get_normalized_quote, market.raw)
            except Exception as exc:  # noqa: BLE001 - skip this market's quote and continue.
                result.record_error(exc)

            if quote is not None and not is_ingestable_quote(quote):
                result.rejected += 1
                continue

            await persist_market_and_quote(session, market, quote)
            result.accepted += 1
            result.persisted += 1
            if result.accepted >= limit:
                await session.commit()
                return result

        next_cursor = _next_cursor(payload)
        if not next_cursor or next_cursor in seen_cursors:
            break
        seen_cursors.add(next_cursor)

    await session.commit()
    return result


async def poll_polymarket_fixed_once(
    session: AsyncSession,
    client: Any,
    market_ids: list[str],
) -> IngestionResult:
    """Fetch, filter, and persist configured Polymarket markets and quotes."""
    result = IngestionResult()
    for market_id in market_ids:
        try:
            market: NormalizedMarket = await asyncio.to_thread(client.get_normalized_market, market_id)
            result.fetched += 1
        except Exception as exc:  # noqa: BLE001 - skip this configured market and continue.
            result.record_error(exc)
            continue

        if not is_ingestable_market(market):
            result.rejected += 1
            continue

        quote: NormalizedQuote | None = None
        try:
            quote = await asyncio.to_thread(client.get_normalized_quote, market.raw)
        except Exception as exc:  # noqa: BLE001 - skip this market's quote and continue.
            result.record_error(exc)

        if quote is not None and not is_ingestable_quote(quote):
            result.rejected += 1
            continue

        await persist_market_and_quote(session, market, quote)
        result.accepted += 1
        result.persisted += 1

    await session.commit()
    return result


async def poll_all_once(
    session: AsyncSession,
    kalshi_client: Any,
    polymarket_client: Any,
    limit: int = 100,
) -> dict[Platform, IngestionResult]:
    """Poll both venues once, allowing one venue to fail without blocking the other."""
    kalshi_result = await poll_kalshi_once(session, kalshi_client, limit=limit)
    polymarket_result = await poll_polymarket_once(session, polymarket_client, limit=limit)
    return {
        Platform.KALSHI: kalshi_result,
        Platform.POLYMARKET: polymarket_result,
    }


async def poll_all_scoped_once(
    session: AsyncSession,
    kalshi_client: Any,
    polymarket_client: Any,
    limit: int = 100,
    scope_mode: str = "sampling",
    kalshi_market_ids: list[str] | None = None,
    polymarket_market_ids: list[str] | None = None,
) -> dict[Platform, IngestionResult]:
    """Poll venues once using either broad sampling or configured fixed scope."""
    mode = scope_mode.strip().lower()
    if mode == "sampling":
        return await poll_all_once(session, kalshi_client, polymarket_client, limit=limit)
    if mode != "fixed":
        raise ValueError("TRADE_LOOP_SCOPE_MODE must be 'sampling' or 'fixed'")

    kalshi_ids = kalshi_market_ids or []
    poly_ids = polymarket_market_ids or []
    if not kalshi_ids and not poly_ids:
        raise ValueError(
            "TRADE_LOOP_SCOPE_MODE=fixed requires POLYMARKET_MARKET_IDS or KALSHI_MARKET_IDS",
        )

    kalshi_result = await poll_kalshi_fixed_once(session, kalshi_client, kalshi_ids)
    polymarket_result = await poll_polymarket_fixed_once(session, polymarket_client, poly_ids)
    return {
        Platform.KALSHI: kalshi_result,
        Platform.POLYMARKET: polymarket_result,
    }


def _extract_polymarket_markets(payload: Any) -> list[dict[str, Any]]:
    """Extract market dictionaries from common py-clob-client response shapes."""
    if isinstance(payload, dict):
        data = payload.get("data", payload.get("markets", []))
        return list(data) if isinstance(data, list) else []
    return list(payload) if isinstance(payload, list) else []


def _next_cursor(payload: Any) -> str | None:
    """Extract the next cursor from a Polymarket market page."""
    if not isinstance(payload, dict):
        return None
    cursor = payload.get("next_cursor")
    return str(cursor) if cursor else None
