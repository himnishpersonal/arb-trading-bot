"""Operational status snapshots and heartbeats."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from arb_bot.db import repository
from arb_bot.db.models import BotHeartbeat, Market, MarketMatch, MarketQuote, Opportunity, Position, Venue
from arb_bot.enums import MatchStatus, OpportunityStatus, PositionStatus


@dataclass(frozen=True)
class BotStatusSnapshot:
    """Compact database-backed operational status."""

    venues: int
    markets: int
    quotes: int
    candidate_matches: int
    confirmed_matches: int
    rejected_matches: int
    detected_opportunities: int
    rejected_opportunities: int
    submitted_opportunities: int
    open_positions: int
    total_exposure: float
    daily_realized_pnl: float
    captured_at: str

    def to_dict(self) -> dict[str, object]:
        """Return JSON-safe snapshot values."""
        return {
            "venues": self.venues,
            "markets": self.markets,
            "quotes": self.quotes,
            "candidate_matches": self.candidate_matches,
            "confirmed_matches": self.confirmed_matches,
            "rejected_matches": self.rejected_matches,
            "detected_opportunities": self.detected_opportunities,
            "rejected_opportunities": self.rejected_opportunities,
            "submitted_opportunities": self.submitted_opportunities,
            "open_positions": self.open_positions,
            "total_exposure": self.total_exposure,
            "daily_realized_pnl": self.daily_realized_pnl,
            "captured_at": self.captured_at,
        }


async def collect_status_snapshot(session: AsyncSession, pnl_date: date | None = None) -> BotStatusSnapshot:
    """Collect a compact status snapshot from persisted state."""
    as_of = pnl_date or datetime.now(UTC).date()
    return BotStatusSnapshot(
        venues=await _count(session, Venue),
        markets=await _count(session, Market),
        quotes=await _count(session, MarketQuote),
        candidate_matches=await _count_matches(session, MatchStatus.CANDIDATE),
        confirmed_matches=await _count_matches(session, MatchStatus.CONFIRMED),
        rejected_matches=await _count_matches(session, MatchStatus.REJECTED),
        detected_opportunities=await _count_opportunities(session, OpportunityStatus.DETECTED),
        rejected_opportunities=await _count_opportunities(session, OpportunityStatus.REJECTED),
        submitted_opportunities=await _count_opportunities(session, OpportunityStatus.SUBMITTED),
        open_positions=await _count_open_positions(session),
        total_exposure=await repository.get_total_exposure(session),
        daily_realized_pnl=await repository.get_daily_realized_pnl(session, as_of),
        captured_at=datetime.now(UTC).isoformat(),
    )


async def write_service_heartbeat(
    session: AsyncSession,
    service_name: str,
    status: str,
    message: str | None,
) -> BotHeartbeat:
    """Write and commit a service heartbeat."""
    heartbeat = await repository.write_heartbeat(session, service_name, status, message)
    await session.commit()
    return heartbeat


async def _count(session: AsyncSession, model: object) -> int:
    result = await session.execute(select(func.count()).select_from(model))
    return int(result.scalar_one())


async def _count_matches(session: AsyncSession, status: MatchStatus) -> int:
    result = await session.execute(
        select(func.count()).select_from(MarketMatch).where(MarketMatch.match_status == status),
    )
    return int(result.scalar_one())


async def _count_opportunities(session: AsyncSession, status: OpportunityStatus) -> int:
    result = await session.execute(
        select(func.count()).select_from(Opportunity).where(Opportunity.status == status),
    )
    return int(result.scalar_one())


async def _count_open_positions(session: AsyncSession) -> int:
    result = await session.execute(
        select(func.count()).select_from(Position).where(Position.status == PositionStatus.OPEN),
    )
    return int(result.scalar_one())
