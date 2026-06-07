#!/usr/bin/env python
"""Generate and review candidate cross-venue market matches."""

from __future__ import annotations

import argparse
import asyncio
from typing import Any

import orjson

from arb_bot.config import get_settings
from arb_bot.db import repository
from arb_bot.db.engine import AsyncSessionLocal, init_db
from arb_bot.enums import MatchStatus
from arb_bot.matching import find_candidate_matches, persist_candidate_matches


def _json_line(payload: dict[str, Any]) -> str:
    """Encode one compact JSON line."""
    return orjson.dumps(payload, option=orjson.OPT_APPEND_NEWLINE).decode("utf-8").rstrip()


async def generate_matches(
    min_similarity: float,
    limit: int | None,
    auto_confirm_min_similarity: float | None,
) -> dict[str, Any]:
    """Generate and persist candidate matches."""
    await init_db()
    async with AsyncSessionLocal() as session:
        candidates = await find_candidate_matches(session, min_similarity=min_similarity, limit=limit)
        result = await persist_candidate_matches(
            session,
            candidates,
            auto_confirm_min_similarity=auto_confirm_min_similarity,
        )
        return {
            "action": "generate",
            "candidates": result.candidates,
            "persisted": result.persisted,
            "auto_confirmed": result.auto_confirmed,
            "rejection_counts": result.rejection_counts,
            "min_similarity": min_similarity,
            "auto_confirm_min_similarity": auto_confirm_min_similarity,
        }


async def list_matches() -> list[dict[str, Any]]:
    """List candidate matches for review."""
    await init_db()
    async with AsyncSessionLocal() as session:
        rows = await repository.get_match_review_rows(session, MatchStatus.CANDIDATE)
        return [_serialize_review_row(row) for row in rows]


async def confirm_match(match_id: int) -> dict[str, Any]:
    """Confirm one candidate match."""
    await init_db()
    async with AsyncSessionLocal() as session:
        match = await repository.confirm_match(session, match_id)
        await session.commit()
        return {"action": "confirm", "match_id": match.id, "status": match.match_status.value}


async def reject_match(match_id: int, notes: str | None) -> dict[str, Any]:
    """Reject one candidate match."""
    await init_db()
    async with AsyncSessionLocal() as session:
        match = await repository.reject_match(session, match_id, notes)
        await session.commit()
        return {
            "action": "reject",
            "match_id": match.id,
            "status": match.match_status.value,
            "notes": match.review_notes,
        }


async def _run(args: argparse.Namespace) -> None:
    """Run selected review actions."""
    ran_action = False
    if args.generate:
        print(_json_line(await generate_matches(args.min_similarity, args.limit, args.auto_confirm_min_similarity)))
        ran_action = True
    if args.confirm is not None:
        print(_json_line(await confirm_match(args.confirm)))
        ran_action = True
    if args.reject is not None:
        print(_json_line(await reject_match(args.reject, args.notes)))
        ran_action = True
    if args.list or not ran_action:
        for row in await list_matches():
            print(_json_line(row))


def _serialize_review_row(row: dict[str, Any]) -> dict[str, Any]:
    """Convert database review row values to JSON-safe primitives."""
    serialized = dict(row)
    status = serialized.get("match_status")
    if isinstance(status, MatchStatus):
        serialized["match_status"] = status.value
    return serialized


def _parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generate", action="store_true")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--confirm", type=int)
    parser.add_argument("--reject", type=int)
    parser.add_argument("--notes")
    parser.add_argument("--min-similarity", type=float, default=settings.MATCH_MIN_SIMILARITY)
    parser.add_argument("--auto-confirm-min-similarity", type=float)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if args.notes and args.reject is None:
        parser.error("--notes requires --reject")
    return args


def main() -> None:
    """CLI entry point."""
    asyncio.run(_run(_parse_args()))


if __name__ == "__main__":
    main()
