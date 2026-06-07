#!/usr/bin/env python
"""Paper execute sized detected opportunities."""

from __future__ import annotations

import argparse
import asyncio
from typing import Any

import orjson

from arb_bot.db.engine import AsyncSessionLocal, init_db
from arb_bot.execution import execute_sized_opportunities


def _json_line(payload: dict[str, Any]) -> str:
    """Encode one compact JSON line."""
    return orjson.dumps(payload, option=orjson.OPT_APPEND_NEWLINE).decode("utf-8").rstrip()


async def paper_execute() -> dict[str, Any]:
    """Paper execute all sized detected opportunities."""
    await init_db()
    async with AsyncSessionLocal() as session:
        result = await execute_sized_opportunities(session)
        return {
            "action": "paper_execute",
            "evaluated": result.evaluated,
            "executed": result.executed,
            "skipped": result.skipped,
        }


async def _run(args: argparse.Namespace) -> None:
    """Run selected paper execution action."""
    if args.execute:
        print(_json_line(await paper_execute()))


def _parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    return parser.parse_args()


def main() -> None:
    """CLI entry point."""
    asyncio.run(_run(_parse_args()))


if __name__ == "__main__":
    main()
