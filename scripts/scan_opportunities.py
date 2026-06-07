#!/usr/bin/env python
"""Scan and list detected arbitrage opportunities from persisted data."""

from __future__ import annotations

import argparse
import asyncio
from typing import Any

import orjson

from arb_bot.config import get_settings
from arb_bot.db import repository
from arb_bot.db.engine import AsyncSessionLocal, init_db
from arb_bot.detection import DetectionConfig, persist_opportunities, scan_confirmed_matches
from arb_bot.enums import Direction, OpportunityStatus


def _json_line(payload: dict[str, Any]) -> str:
    """Encode one compact JSON line."""
    return orjson.dumps(payload, option=orjson.OPT_APPEND_NEWLINE).decode("utf-8").rstrip()


async def scan_opportunities(config: DetectionConfig) -> dict[str, Any]:
    """Detect and persist opportunities from confirmed matches."""
    await init_db()
    async with AsyncSessionLocal() as session:
        candidates, scan_result = await scan_confirmed_matches(session, config)
        persist_result = await persist_opportunities(session, candidates)
        return {
            "action": "scan",
            "scanned_matches": scan_result.scanned_matches,
            "missing_quotes": scan_result.missing_quotes,
            "candidates": scan_result.candidates,
            "persisted": persist_result.persisted,
            "min_gross_spread": config.min_gross_spread,
            "min_net_edge": config.min_net_edge,
        }


async def list_opportunities() -> list[dict[str, Any]]:
    """List detected opportunities for review."""
    await init_db()
    async with AsyncSessionLocal() as session:
        rows = await repository.get_opportunity_review_rows(session, OpportunityStatus.DETECTED)
        return [_serialize_review_row(row) for row in rows]


async def _run(args: argparse.Namespace) -> None:
    """Run selected opportunity scan actions."""
    config = DetectionConfig.from_cents(
        min_gross_spread_cents=args.min_gross_spread_cents,
        min_net_edge_cents=args.min_net_edge_cents,
        estimated_fee_cents=args.estimated_fee_cents,
        estimated_slippage_cents_per_leg=args.estimated_slippage_cents_per_leg,
    )
    if args.scan:
        print(_json_line(await scan_opportunities(config)))
    if args.list or not args.scan:
        for row in await list_opportunities():
            print(_json_line(row))


def _serialize_review_row(row: dict[str, Any]) -> dict[str, Any]:
    """Convert database review row values to JSON-safe primitives."""
    serialized = dict(row)
    direction = serialized.get("direction")
    status = serialized.get("status")
    if isinstance(direction, Direction):
        serialized["direction"] = direction.value
    if isinstance(status, OpportunityStatus):
        serialized["status"] = status.value
    return serialized


def _parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scan", action="store_true")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--min-gross-spread-cents", type=float, default=settings.MIN_GROSS_SPREAD_CENTS)
    parser.add_argument("--min-net-edge-cents", type=float, default=settings.MIN_NET_EDGE_CENTS)
    parser.add_argument("--estimated-fee-cents", type=float, default=settings.ESTIMATED_FEE_CENTS)
    parser.add_argument(
        "--estimated-slippage-cents-per-leg",
        type=float,
        default=settings.MAX_LEG_SLIPPAGE_CENTS,
    )
    return parser.parse_args()


def main() -> None:
    """CLI entry point."""
    asyncio.run(_run(_parse_args()))


if __name__ == "__main__":
    main()
