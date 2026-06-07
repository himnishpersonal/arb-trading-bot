#!/usr/bin/env python
"""Replay persisted quote history and report arbitrage opportunity metrics."""

from __future__ import annotations

import argparse
import asyncio
from typing import Any

import orjson

from arb_bot.backtest import BacktestConfig, run_backtest
from arb_bot.config import get_settings
from arb_bot.db.engine import AsyncSessionLocal, init_db
from arb_bot.detection import DetectionConfig


def _json_line(payload: dict[str, Any]) -> str:
    """Encode one compact JSON line."""
    return orjson.dumps(payload, option=orjson.OPT_APPEND_NEWLINE).decode("utf-8").rstrip()


async def _run(args: argparse.Namespace) -> None:
    settings = get_settings()
    detection = DetectionConfig.from_cents(
        min_gross_spread_cents=args.min_gross_spread_cents,
        min_net_edge_cents=args.min_net_edge_cents,
        estimated_fee_cents=args.estimated_fee_cents,
        estimated_slippage_cents_per_leg=args.estimated_slippage_cents_per_leg,
    )
    config = BacktestConfig(
        detection=detection,
        quote_pair_tolerance_sec=args.quote_pair_tolerance_sec,
        max_position_notional=args.max_position_notional,
        min_depth_contracts=args.min_depth_contracts,
        cooldown_minutes=args.cooldown_minutes,
        start_at=args.start_at,
        end_at=args.end_at,
    )
    await init_db()
    async with AsyncSessionLocal() as session:
        report = await run_backtest(session, config)

    payload = {
        "action": "backtest",
        "db_path": settings.DB_PATH,
        "quote_pair_tolerance_sec": config.quote_pair_tolerance_sec,
        "max_position_notional": config.max_position_notional,
        "min_depth_contracts": config.min_depth_contracts,
        "cooldown_minutes": config.cooldown_minutes,
        "min_gross_spread": detection.min_gross_spread,
        "min_net_edge": detection.min_net_edge,
        "estimated_fees": detection.estimated_fees,
        "estimated_slippage": detection.estimated_slippage,
        **report.to_dict(),
    }
    print(_json_line(payload))


def _parse_args() -> argparse.Namespace:
    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-at")
    parser.add_argument("--end-at")
    parser.add_argument("--quote-pair-tolerance-sec", type=float, default=5.0)
    parser.add_argument("--max-position-notional", type=float, default=25.0)
    parser.add_argument("--min-depth-contracts", type=int, default=25)
    parser.add_argument("--cooldown-minutes", type=float, default=10.0)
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
