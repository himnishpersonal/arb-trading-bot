#!/usr/bin/env python
"""Read-only live API smoke test for normalized market ingestion."""

from __future__ import annotations

import argparse
import asyncio
from typing import Any

import orjson

from arb_bot.clients.kalshi import KalshiClient
from arb_bot.clients.polymarket import PolymarketClient, normalize_polymarket_market
from arb_bot.db.engine import AsyncSessionLocal, init_db
from arb_bot.enums import Platform
from arb_bot.ingestion.filters import is_ingestable_market
from arb_bot.ingestion.poller import (
    IngestionResult,
    poll_all_once,
    poll_kalshi_once,
    poll_polymarket_once,
)


def _json_line(payload: dict[str, Any]) -> str:
    """Encode one compact JSON line."""
    return orjson.dumps(payload, option=orjson.OPT_APPEND_NEWLINE).decode("utf-8").rstrip()


def _extract_polymarket_markets(payload: Any) -> list[dict[str, Any]]:
    """Extract market dictionaries from common py-clob-client response shapes."""
    if isinstance(payload, dict):
        data = payload.get("data", payload.get("markets", []))
        return list(data) if isinstance(data, list) else []
    return list(payload) if isinstance(payload, list) else []


def _print_result(venue: Platform, result: IngestionResult) -> None:
    """Print one persisted ingestion result summary."""
    print(
        _json_line(
            {
                "venue": venue.value,
                "fetched": result.fetched,
                "accepted": result.accepted,
                "rejected": result.rejected,
                "persisted": result.persisted,
                "errors": result.errors,
                "error_messages": result.error_messages,
            },
        ),
    )


async def _print_kalshi_samples(limit: int) -> None:
    """Fetch Kalshi normalized samples without writing to the database."""
    async with KalshiClient() as client:
        markets = await client.get_normalized_markets(status="open", limit=limit)
        for market in markets[:limit]:
            sample: dict[str, Any] = {"venue": Platform.KALSHI.value, "market": market.model_dump()}
            try:
                quote = await client.get_normalized_quote(market.external_market_id)
            except Exception as exc:  # noqa: BLE001 - smoke output should show partial failures.
                sample["quote_error"] = str(exc)
            else:
                sample["quote"] = quote.model_dump()
            print(_json_line(sample))


def _print_polymarket_samples(limit: int) -> None:
    """Fetch Polymarket normalized samples without writing to the database."""
    client = PolymarketClient()
    next_cursor: str | None = None
    seen_cursors: set[str] = set()
    printed = 0
    for _ in range(10):
        payload = client.get_markets(next_cursor)
        for raw_market in _extract_polymarket_markets(payload):
            market = normalize_polymarket_market(raw_market)
            if not is_ingestable_market(market):
                continue
            sample: dict[str, Any] = {"venue": Platform.POLYMARKET.value, "market": market.model_dump()}
            try:
                quote = client.get_normalized_quote(raw_market)
            except Exception as exc:  # noqa: BLE001 - smoke output should show partial failures.
                sample["quote_error"] = str(exc)
            else:
                sample["quote"] = quote.model_dump()
            print(_json_line(sample))
            printed += 1
            if printed >= limit:
                return
        next_cursor = _next_cursor(payload)
        if not next_cursor or next_cursor in seen_cursors:
            return
        seen_cursors.add(next_cursor)


async def _run_persisted_smoke(venue: str, limit: int) -> None:
    """Run the ingestion poller and persist samples to SQLite."""
    await init_db()
    async with AsyncSessionLocal() as session:
        if venue == "kalshi":
            async with KalshiClient() as kalshi_client:
                _print_result(Platform.KALSHI, await poll_kalshi_once(session, kalshi_client, limit=limit))
        elif venue == "polymarket":
            polymarket_client = PolymarketClient()
            _print_result(
                Platform.POLYMARKET,
                await poll_polymarket_once(session, polymarket_client, limit=limit),
            )
        else:
            async with KalshiClient() as kalshi_client:
                polymarket_client = PolymarketClient()
                results = await poll_all_once(session, kalshi_client, polymarket_client, limit=limit)
            for platform, result in results.items():
                _print_result(platform, result)


async def _run(args: argparse.Namespace) -> None:
    """Run the selected smoke workflow."""
    if args.persist:
        await _run_persisted_smoke(args.venue, args.limit)
        return

    if args.venue in {"kalshi", "both"}:
        await _print_kalshi_samples(args.limit)
    if args.venue in {"polymarket", "both"}:
        _print_polymarket_samples(args.limit)


def _parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--venue", choices=["kalshi", "polymarket", "both"], default="both")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--persist", action="store_true")
    return parser.parse_args()


def _next_cursor(payload: Any) -> str | None:
    """Extract a next cursor from a Polymarket market page."""
    if not isinstance(payload, dict):
        return None
    cursor = payload.get("next_cursor")
    return str(cursor) if cursor else None


def main() -> None:
    """CLI entry point."""
    asyncio.run(_run(_parse_args()))


if __name__ == "__main__":
    main()
