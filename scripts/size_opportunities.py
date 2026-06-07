#!/usr/bin/env python
"""Evaluate detected opportunities against sizing and risk limits."""

from __future__ import annotations

import argparse
import asyncio
from typing import Any

import orjson

from arb_bot.config import get_settings
from arb_bot.db import repository
from arb_bot.db.engine import AsyncSessionLocal, init_db
from arb_bot.enums import Direction, OpportunityStatus
from arb_bot.risk import RiskConfig, evaluate_detected_opportunities


def _json_line(payload: dict[str, Any]) -> str:
    """Encode one compact JSON line."""
    return orjson.dumps(payload, option=orjson.OPT_APPEND_NEWLINE).decode("utf-8").rstrip()


async def evaluate_opportunities(config: RiskConfig) -> dict[str, Any]:
    """Evaluate detected opportunities and persist risk decisions."""
    await init_db()
    async with AsyncSessionLocal() as session:
        result = await evaluate_detected_opportunities(session, config)
        return {
            "action": "evaluate",
            "evaluated": result.evaluated,
            "approved": result.approved,
            "rejected": result.rejected,
        }


async def list_opportunities(status: OpportunityStatus) -> list[dict[str, Any]]:
    """List opportunities by status."""
    await init_db()
    async with AsyncSessionLocal() as session:
        rows = await repository.get_opportunity_review_rows(session, status)
        return [_serialize_review_row(row) for row in rows]


async def _run(args: argparse.Namespace) -> None:
    """Run selected sizing actions."""
    config = RiskConfig.from_cents(
        max_position_notional_cents=args.max_position_notional_cents,
        max_total_exposure_cents=args.max_total_exposure_cents,
        daily_loss_limit_cents=args.daily_loss_limit_cents,
        max_concurrent_positions=args.max_concurrent_positions,
        min_orderbook_depth_contracts=args.min_orderbook_depth_contracts,
    )
    if args.evaluate:
        print(_json_line(await evaluate_opportunities(config)))
    if args.list or not args.evaluate:
        for row in await list_opportunities(args.status):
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
    parser.add_argument("--evaluate", action="store_true")
    parser.add_argument("--list", action="store_true")
    parser.add_argument(
        "--status",
        choices=[status.value for status in OpportunityStatus],
        type=OpportunityStatus,
        default=OpportunityStatus.DETECTED,
    )
    parser.add_argument("--max-position-notional-cents", type=int, default=settings.MAX_POSITION_NOTIONAL_CENTS)
    parser.add_argument("--max-total-exposure-cents", type=int, default=settings.MAX_TOTAL_EXPOSURE_CENTS)
    parser.add_argument("--daily-loss-limit-cents", type=int, default=settings.DAILY_LOSS_LIMIT_CENTS)
    parser.add_argument("--max-concurrent-positions", type=int, default=settings.MAX_CONCURRENT_POSITIONS)
    parser.add_argument("--min-orderbook-depth-contracts", type=int, default=settings.MIN_ORDERBOOK_DEPTH_CONTRACTS)
    return parser.parse_args()


def main() -> None:
    """CLI entry point."""
    asyncio.run(_run(_parse_args()))


if __name__ == "__main__":
    main()
