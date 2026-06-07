"""Async repository helpers for database persistence."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, insert, select, update
from sqlalchemy.orm import aliased
from sqlalchemy.ext.asyncio import AsyncSession

from arb_bot.db.models import (
    Balance,
    BotHeartbeat,
    BotCycleLog,
    ExecutionBatch,
    Fill,
    Market,
    MarketMatch,
    MarketQuote,
    Opportunity,
    Order,
    PnlSnapshot,
    Position,
    PositionLeg,
    Venue,
)
from arb_bot.enums import ExecutionBatchState, MarketStatus, MatchStatus, OpportunityStatus, Platform, PositionStatus


def _utc_now_iso() -> str:
    """Return the current UTC timestamp as an ISO-8601 string."""
    return datetime.now(UTC).isoformat()


async def upsert_venue(session: AsyncSession, code: Platform, name: str) -> Venue:
    """Insert or update a venue identified by its platform code."""
    result = await session.execute(select(Venue).where(Venue.code == code))
    venue = result.scalar_one_or_none()
    if venue is None:
        insert_result = await session.execute(
            insert(Venue).values(code=code, name=name).returning(Venue),
        )
        return insert_result.scalar_one()
    venue.name = name
    venue.updated_at = _utc_now_iso()
    await session.flush()
    await session.refresh(venue)
    return venue


async def get_venue_by_platform(session: AsyncSession, platform: Platform) -> Venue | None:
    """Return a venue by platform code."""
    result = await session.execute(select(Venue).where(Venue.code == platform))
    return result.scalar_one_or_none()


async def get_market_by_platform_external_id(
    session: AsyncSession,
    platform: Platform,
    external_market_id: str,
) -> Market | None:
    """Return one market by platform and external market ID."""
    result = await session.execute(
        select(Market)
        .join(Venue)
        .where(
            Venue.code == platform,
            Market.external_market_id == external_market_id,
        ),
    )
    return result.scalar_one_or_none()


async def upsert_market(
    session: AsyncSession,
    venue_id: int,
    external_market_id: str,
    **fields: Any,
) -> Market:
    """Insert or update a market identified by venue and external market ID."""
    result = await session.execute(
        select(Market).where(
            Market.venue_id == venue_id,
            Market.external_market_id == external_market_id,
        ),
    )
    market = result.scalar_one_or_none()
    if market is None:
        insert_result = await session.execute(
            insert(Market)
            .values(
                venue_id=venue_id,
                external_market_id=external_market_id,
                **fields,
            )
            .returning(Market),
        )
        return insert_result.scalar_one()
    for key, value in fields.items():
        setattr(market, key, value)
    market.updated_at = _utc_now_iso()
    await session.flush()
    await session.refresh(market)
    return market


async def insert_quote(session: AsyncSession, market_id: int, **fields: Any) -> MarketQuote:
    """Insert a quote snapshot for a market."""
    result = await session.execute(
        insert(MarketQuote).values(market_id=market_id, **fields).returning(MarketQuote),
    )
    return result.scalar_one()


async def upsert_match(
    session: AsyncSession,
    poly_market_id: int,
    kalshi_market_id: int,
    similarity_score: float,
    rule_overlap_score: float | None,
) -> MarketMatch:
    """Insert or update a cross-platform market match."""
    result = await session.execute(
        select(MarketMatch).where(
            MarketMatch.polymarket_market_id == poly_market_id,
            MarketMatch.kalshi_market_id == kalshi_market_id,
        ),
    )
    market_match = result.scalar_one_or_none()
    if market_match is None:
        insert_result = await session.execute(
            insert(MarketMatch)
            .values(
                polymarket_market_id=poly_market_id,
                kalshi_market_id=kalshi_market_id,
                similarity_score=similarity_score,
                rule_overlap_score=rule_overlap_score,
                match_status=MatchStatus.CANDIDATE,
            )
            .returning(MarketMatch),
        )
        return insert_result.scalar_one()
    market_match.similarity_score = similarity_score
    market_match.rule_overlap_score = rule_overlap_score
    market_match.updated_at = _utc_now_iso()
    await session.flush()
    await session.refresh(market_match)
    return market_match


async def confirm_match(session: AsyncSession, match_id: int) -> MarketMatch:
    """Mark a match as confirmed."""
    await session.execute(
        update(MarketMatch)
        .where(MarketMatch.id == match_id)
        .values(match_status=MatchStatus.CONFIRMED, updated_at=_utc_now_iso()),
    )
    result = await session.execute(select(MarketMatch).where(MarketMatch.id == match_id))
    return result.scalar_one()


async def reject_match(session: AsyncSession, match_id: int, notes: str | None) -> MarketMatch:
    """Mark a match as rejected and store review notes."""
    await session.execute(
        update(MarketMatch)
        .where(MarketMatch.id == match_id)
        .values(
            match_status=MatchStatus.REJECTED,
            review_notes=notes,
            updated_at=_utc_now_iso(),
        ),
    )
    result = await session.execute(select(MarketMatch).where(MarketMatch.id == match_id))
    return result.scalar_one()


async def insert_opportunity(session: AsyncSession, **fields: Any) -> Opportunity:
    """Insert an arbitrage opportunity."""
    result = await session.execute(insert(Opportunity).values(**fields).returning(Opportunity))
    return result.scalar_one()


async def update_opportunity_status(
    session: AsyncSession,
    opp_id: int,
    status: OpportunityStatus,
    rejection_reason: str | None,
) -> Opportunity:
    """Update the status and optional rejection reason for an opportunity."""
    await session.execute(
        update(Opportunity)
        .where(Opportunity.id == opp_id)
        .values(status=status, rejection_reason=rejection_reason),
    )
    result = await session.execute(select(Opportunity).where(Opportunity.id == opp_id))
    return result.scalar_one()


async def update_opportunity_recommendation(
    session: AsyncSession,
    opp_id: int,
    recommended_size: int | None,
    status: OpportunityStatus,
    rejection_reason: str | None,
) -> Opportunity:
    """Update opportunity sizing recommendation and risk status."""
    await session.execute(
        update(Opportunity)
        .where(Opportunity.id == opp_id)
        .values(
            recommended_size=recommended_size,
            status=status,
            rejection_reason=rejection_reason,
        ),
    )
    result = await session.execute(select(Opportunity).where(Opportunity.id == opp_id))
    return result.scalar_one()


async def get_sized_detected_opportunities(session: AsyncSession) -> list[Opportunity]:
    """Return detected opportunities with a positive recommended size."""
    result = await session.execute(
        select(Opportunity)
        .where(
            Opportunity.status == OpportunityStatus.DETECTED,
            Opportunity.recommended_size.is_not(None),
            Opportunity.recommended_size > 0,
        )
        .order_by(Opportunity.net_edge.desc(), Opportunity.id),
    )
    return list(result.scalars().all())


async def insert_execution_batch(
    session: AsyncSession,
    opportunity_id: int,
    batch_uuid: str,
    target_contracts: int,
) -> ExecutionBatch:
    """Insert a new paired execution batch."""
    result = await session.execute(
        insert(ExecutionBatch)
        .values(
            opportunity_id=opportunity_id,
            batch_uuid=batch_uuid,
            state=ExecutionBatchState.PENDING,
            target_contracts=target_contracts,
            filled_contracts=0,
            started_at=_utc_now_iso(),
        )
        .returning(ExecutionBatch),
    )
    return result.scalar_one()


async def update_batch_state(
    session: AsyncSession,
    batch_id: int,
    state: ExecutionBatchState,
    **fields: Any,
) -> ExecutionBatch:
    """Update an execution batch state and any additional fields."""
    values = dict(fields)
    values["state"] = state
    await session.execute(
        update(ExecutionBatch)
        .where(ExecutionBatch.id == batch_id)
        .values(**values),
    )
    result = await session.execute(select(ExecutionBatch).where(ExecutionBatch.id == batch_id))
    return result.scalar_one()


async def insert_order(
    session: AsyncSession,
    batch_id: int,
    venue_id: int,
    market_id: int,
    client_order_id: str,
    **fields: Any,
) -> Order:
    """Insert a new venue order."""
    values = dict(fields)
    values.setdefault("updated_at", _utc_now_iso())
    result = await session.execute(
        insert(Order)
        .values(
            execution_batch_id=batch_id,
            venue_id=venue_id,
            market_id=market_id,
            client_order_id=client_order_id,
            **values,
        )
        .returning(Order),
    )
    return result.scalar_one()


async def update_order(session: AsyncSession, order_id: int, **fields: Any) -> Order:
    """Update an existing order."""
    values = dict(fields)
    values.setdefault("updated_at", _utc_now_iso())
    await session.execute(
        update(Order)
        .where(Order.id == order_id)
        .values(**values),
    )
    result = await session.execute(select(Order).where(Order.id == order_id))
    return result.scalar_one()


async def insert_fill(session: AsyncSession, order_id: int, **fields: Any) -> Fill:
    """Insert an order fill."""
    result = await session.execute(insert(Fill).values(order_id=order_id, **fields).returning(Fill))
    return result.scalar_one()


async def open_position(
    session: AsyncSession,
    batch_id: int,
    match_id: int,
    **fields: Any,
) -> Position:
    """Insert a newly opened paired position."""
    result = await session.execute(
        insert(Position)
        .values(
            execution_batch_id=batch_id,
            market_match_id=match_id,
            **fields,
        )
        .returning(Position),
    )
    return result.scalar_one()


async def insert_position_leg(
    session: AsyncSession,
    position_id: int,
    venue_id: int,
    market_id: int,
    **fields: Any,
) -> PositionLeg:
    """Insert one leg of an opened paired position."""
    result = await session.execute(
        insert(PositionLeg)
        .values(
            position_id=position_id,
            venue_id=venue_id,
            market_id=market_id,
            **fields,
        )
        .returning(PositionLeg),
    )
    return result.scalar_one()


async def close_position(
    session: AsyncSession,
    position_id: int,
    status: PositionStatus,
) -> Position:
    """Close a position with a terminal status and close timestamp."""
    await session.execute(
        update(Position)
        .where(Position.id == position_id)
        .values(status=status, closed_at=_utc_now_iso()),
    )
    result = await session.execute(select(Position).where(Position.id == position_id))
    return result.scalar_one()


async def insert_pnl_snapshot(session: AsyncSession, **fields: Any) -> PnlSnapshot:
    """Insert a portfolio P&L snapshot."""
    result = await session.execute(insert(PnlSnapshot).values(**fields).returning(PnlSnapshot))
    return result.scalar_one()


async def upsert_balance(session: AsyncSession, venue_id: int, **fields: Any) -> Balance:
    """Insert or update the latest balance row for a venue."""
    result = await session.execute(select(Balance).where(Balance.venue_id == venue_id))
    balance = result.scalar_one_or_none()
    if balance is None:
        insert_result = await session.execute(
            insert(Balance).values(venue_id=venue_id, **fields).returning(Balance),
        )
        return insert_result.scalar_one()
    for key, value in fields.items():
        setattr(balance, key, value)
    await session.flush()
    await session.refresh(balance)
    return balance


async def write_heartbeat(
    session: AsyncSession,
    service_name: str,
    status: str,
    message: str | None,
) -> BotHeartbeat:
    """Insert a heartbeat record for a long-running service."""
    result = await session.execute(
        insert(BotHeartbeat)
        .values(
            service_name=service_name,
            status=status,
            message=message,
            created_at=_utc_now_iso(),
        )
        .returning(BotHeartbeat),
    )
    return result.scalar_one()


async def insert_cycle_log(session: AsyncSession, **fields: Any) -> BotCycleLog:
    """Insert one continuous loop cycle summary."""
    result = await session.execute(insert(BotCycleLog).values(**fields).returning(BotCycleLog))
    return result.scalar_one()


async def get_latest_heartbeat(session: AsyncSession, service_name: str | None = None) -> BotHeartbeat | None:
    """Return the latest heartbeat, optionally for a single service."""
    stmt = select(BotHeartbeat)
    if service_name is not None:
        stmt = stmt.where(BotHeartbeat.service_name == service_name)
    result = await session.execute(stmt.order_by(BotHeartbeat.created_at.desc(), BotHeartbeat.id.desc()).limit(1))
    return result.scalar_one_or_none()


async def get_latest_cycle_log(session: AsyncSession) -> BotCycleLog | None:
    """Return the latest continuous loop cycle summary."""
    result = await session.execute(
        select(BotCycleLog).order_by(BotCycleLog.cycle_started_at.desc(), BotCycleLog.id.desc()).limit(1),
    )
    return result.scalar_one_or_none()


async def get_open_positions(session: AsyncSession) -> list[Position]:
    """Return all currently open positions."""
    result = await session.execute(select(Position).where(Position.status == PositionStatus.OPEN))
    return list(result.scalars().all())


async def get_confirmed_matches(session: AsyncSession) -> list[MarketMatch]:
    """Return all confirmed cross-platform market matches."""
    result = await session.execute(
        select(MarketMatch)
        .where(MarketMatch.match_status == MatchStatus.CONFIRMED)
        .order_by(MarketMatch.id),
    )
    return list(result.scalars().all())


async def get_market_match_by_id(session: AsyncSession, match_id: int) -> MarketMatch | None:
    """Return a market match by primary key."""
    result = await session.execute(select(MarketMatch).where(MarketMatch.id == match_id))
    return result.scalar_one_or_none()


async def get_latest_quote(session: AsyncSession, market_id: int) -> MarketQuote | None:
    """Return the latest quote snapshot for a market."""
    result = await session.execute(
        select(MarketQuote)
        .where(MarketQuote.market_id == market_id)
        .order_by(MarketQuote.captured_at.desc(), MarketQuote.id.desc())
        .limit(1),
    )
    return result.scalar_one_or_none()


async def get_quote_by_id(session: AsyncSession, quote_id: int | None) -> MarketQuote | None:
    """Return a quote by primary key."""
    if quote_id is None:
        return None
    result = await session.execute(select(MarketQuote).where(MarketQuote.id == quote_id))
    return result.scalar_one_or_none()


async def get_detected_opportunities(session: AsyncSession) -> list[Opportunity]:
    """Return currently detected opportunities awaiting risk evaluation."""
    result = await session.execute(
        select(Opportunity)
        .where(Opportunity.status == OpportunityStatus.DETECTED)
        .order_by(Opportunity.net_edge.desc(), Opportunity.id),
    )
    return list(result.scalars().all())


async def get_open_markets_by_platform(session: AsyncSession, platform: Platform) -> list[Market]:
    """Return open markets for a specific platform."""
    result = await session.execute(
        select(Market)
        .join(Venue)
        .where(
            Venue.code == platform,
            Market.status == MarketStatus.OPEN,
        )
        .order_by(Market.title),
    )
    return list(result.scalars().all())


async def get_rejected_match_pairs(session: AsyncSession) -> set[tuple[int, int]]:
    """Return rejected Polymarket/Kalshi market ID pairs."""
    result = await session.execute(
        select(MarketMatch.polymarket_market_id, MarketMatch.kalshi_market_id).where(
            MarketMatch.match_status == MatchStatus.REJECTED,
        ),
    )
    return {(poly_id, kalshi_id) for poly_id, kalshi_id in result.all()}


async def get_match_review_rows(
    session: AsyncSession,
    status: MatchStatus = MatchStatus.CANDIDATE,
) -> list[dict[str, object]]:
    """Return match rows with market titles for review tooling."""
    poly_market = aliased(Market)
    kalshi_market = aliased(Market)
    result = await session.execute(
        select(
            MarketMatch.id,
            MarketMatch.similarity_score,
            MarketMatch.rule_overlap_score,
            MarketMatch.match_status,
            poly_market.id.label("polymarket_market_id"),
            poly_market.external_market_id.label("polymarket_external_market_id"),
            poly_market.title.label("polymarket_title"),
            kalshi_market.id.label("kalshi_market_id"),
            kalshi_market.external_market_id.label("kalshi_external_market_id"),
            kalshi_market.title.label("kalshi_title"),
        )
        .join(poly_market, MarketMatch.polymarket_market_id == poly_market.id)
        .join(kalshi_market, MarketMatch.kalshi_market_id == kalshi_market.id)
        .where(MarketMatch.match_status == status)
        .order_by(MarketMatch.similarity_score.desc(), MarketMatch.id),
    )
    return [dict(row._mapping) for row in result.all()]


async def get_opportunity_review_rows(
    session: AsyncSession,
    status: OpportunityStatus = OpportunityStatus.DETECTED,
) -> list[dict[str, object]]:
    """Return detected opportunities with match and quote context."""
    poly_market = aliased(Market)
    kalshi_market = aliased(Market)
    result = await session.execute(
        select(
            Opportunity.id,
            Opportunity.market_match_id,
            Opportunity.direction,
            Opportunity.gross_cost,
            Opportunity.gross_spread,
            Opportunity.estimated_fees,
            Opportunity.estimated_slippage,
            Opportunity.net_edge,
            Opportunity.recommended_size,
            Opportunity.status,
            Opportunity.rejection_reason,
            Opportunity.detected_at,
            poly_market.title.label("polymarket_title"),
            kalshi_market.title.label("kalshi_title"),
            Opportunity.poly_quote_id,
            Opportunity.kalshi_quote_id,
        )
        .join(MarketMatch, Opportunity.market_match_id == MarketMatch.id)
        .join(poly_market, MarketMatch.polymarket_market_id == poly_market.id)
        .join(kalshi_market, MarketMatch.kalshi_market_id == kalshi_market.id)
        .where(Opportunity.status == status)
        .order_by(Opportunity.net_edge.desc(), Opportunity.id.desc()),
    )
    return [dict(row._mapping) for row in result.all()]


async def get_daily_realized_pnl(session: AsyncSession, date: date) -> float:
    """Return the total realized P&L for positions closed on a UTC calendar date."""
    day_start = datetime.combine(date, datetime.min.time(), tzinfo=UTC).isoformat()
    day_end = datetime.combine(date + timedelta(days=1), datetime.min.time(), tzinfo=UTC).isoformat()
    result = await session.execute(
        select(func.coalesce(func.sum(Position.realized_pnl), 0.0)).where(
            Position.closed_at.is_not(None),
            Position.closed_at >= day_start,
            Position.closed_at < day_end,
        ),
    )
    return float(result.scalar_one())


async def get_total_exposure(session: AsyncSession) -> float:
    """Return total open position entry cost exposure."""
    result = await session.execute(
        select(func.coalesce(func.sum(Position.entry_cost), 0.0)).where(
            Position.status == PositionStatus.OPEN,
        ),
    )
    return float(result.scalar_one())
