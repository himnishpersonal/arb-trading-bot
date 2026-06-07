#!/usr/bin/env python
"""Print bot status or write a service heartbeat."""

from __future__ import annotations

import argparse
import asyncio
from typing import Any

import orjson

from arb_bot.db.engine import AsyncSessionLocal, init_db
from arb_bot.ops import collect_status_snapshot, write_service_heartbeat


def _json_line(payload: dict[str, Any]) -> str:
    """Encode one compact JSON line."""
    return orjson.dumps(payload, option=orjson.OPT_APPEND_NEWLINE).decode("utf-8").rstrip()


async def print_status() -> dict[str, Any]:
    """Collect and return operational status."""
    await init_db()
    async with AsyncSessionLocal() as session:
        return collect_status_payload(await collect_status_snapshot(session))


async def write_heartbeat(service_name: str, status: str, message: str | None) -> dict[str, Any]:
    """Write one heartbeat row."""
    await init_db()
    async with AsyncSessionLocal() as session:
        heartbeat = await write_service_heartbeat(session, service_name, status, message)
        return {
            "action": "heartbeat",
            "id": heartbeat.id,
            "service_name": heartbeat.service_name,
            "status": heartbeat.status,
            "message": heartbeat.message,
            "created_at": heartbeat.created_at,
        }


def collect_status_payload(snapshot: object) -> dict[str, Any]:
    """Serialize a status snapshot."""
    return snapshot.to_dict()


async def _run(args: argparse.Namespace) -> None:
    """Run selected operations action."""
    if args.heartbeat:
        print(_json_line(await write_heartbeat(args.service, args.status, args.message)))
        return
    print(_json_line(await print_status()))


def _parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--heartbeat", action="store_true")
    parser.add_argument("--service", default="manual")
    parser.add_argument("--status", default="ok")
    parser.add_argument("--message")
    return parser.parse_args()


def main() -> None:
    """CLI entry point."""
    asyncio.run(_run(_parse_args()))


if __name__ == "__main__":
    main()
