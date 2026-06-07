"""Paper execution for approved detected opportunities."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from arb_bot.db import repository
from arb_bot.db.models import ExecutionBatch, Opportunity
from arb_bot.enums import (
    Direction,
    ExecutionBatchState,
    OpportunityStatus,
    OrderStatus,
    OrderType,
    Platform,
    PositionStatus,
    Side,
)


@dataclass(frozen=True)
class PaperExecutionResult:
    """Summary for paper execution."""

    evaluated: int
    executed: int
    skipped: int


async def execute_sized_opportunities(session: AsyncSession) -> PaperExecutionResult:
    """Paper execute all detected opportunities with recommended sizes."""
    opportunities = await repository.get_sized_detected_opportunities(session)
    executed = 0
    skipped = 0
    for opportunity in opportunities:
        batch = await execute_opportunity(session, opportunity)
        if batch is None:
            skipped += 1
        else:
            executed += 1
    await session.commit()
    return PaperExecutionResult(evaluated=len(opportunities), executed=executed, skipped=skipped)


async def execute_opportunity(session: AsyncSession, opportunity: Opportunity) -> ExecutionBatch | None:
    """Paper execute one sized opportunity into filled orders and an open position."""
    if opportunity.status != OpportunityStatus.DETECTED or not opportunity.recommended_size:
        return None

    market_match = await repository.get_market_match_by_id(session, opportunity.market_match_id)
    poly_quote = await repository.get_quote_by_id(session, opportunity.poly_quote_id)
    kalshi_quote = await repository.get_quote_by_id(session, opportunity.kalshi_quote_id)
    if market_match is None or poly_quote is None or kalshi_quote is None:
        await repository.update_opportunity_recommendation(
            session,
            opportunity.id,
            opportunity.recommended_size,
            OpportunityStatus.REJECTED,
            "missing_execution_data",
        )
        return None

    legs = _execution_legs(opportunity, poly_quote, kalshi_quote)
    if legs is None:
        await repository.update_opportunity_recommendation(
            session,
            opportunity.id,
            opportunity.recommended_size,
            OpportunityStatus.REJECTED,
            "missing_execution_price",
        )
        return None

    now = datetime.now(UTC).isoformat()
    quantity = opportunity.recommended_size
    batch_uuid = f"paper-{uuid4()}"
    batch = await repository.insert_execution_batch(session, opportunity.id, batch_uuid, quantity)
    await repository.update_batch_state(session, batch.id, ExecutionBatchState.SUBMITTING)

    for platform, market_id, side, price in legs:
        venue = await repository.get_venue_by_platform(session, platform)
        if venue is None:
            await repository.update_batch_state(
                session,
                batch.id,
                ExecutionBatchState.FAILED,
                failure_reason=f"missing venue {platform.value}",
                ended_at=now,
            )
            return None
        order = await repository.insert_order(
            session,
            batch.id,
            venue.id,
            market_id,
            f"{batch_uuid}-{platform.value}-{side.value}",
            external_order_id=f"{batch_uuid}-{platform.value}-{side.value}",
            side=side,
            order_type=OrderType.LIMIT,
            price=price,
            quantity=quantity,
            filled_quantity=quantity,
            avg_fill_price=price,
            status=OrderStatus.FILLED,
            submitted_at=now,
        )
        await repository.insert_fill(
            session,
            order.id,
            external_fill_id=f"{order.client_order_id}-fill",
            fill_time=now,
            price=price,
            quantity=quantity,
            fee=(opportunity.estimated_fees * quantity) / 2.0,
            liquidity_role="paper",
        )

    position = await repository.open_position(
        session,
        batch.id,
        market_match.id,
        direction=opportunity.direction,
        contracts=quantity,
        entry_cost=opportunity.gross_cost * quantity,
        max_payout=float(quantity),
        status=PositionStatus.OPEN,
        opened_at=now,
        closed_at=None,
        realized_pnl=None,
    )
    for platform, market_id, side, price in legs:
        venue = await repository.get_venue_by_platform(session, platform)
        await repository.insert_position_leg(
            session,
            position.id,
            venue.id,
            market_id,
            side=side,
            contracts=quantity,
            avg_entry_price=price,
            fees_paid=(opportunity.estimated_fees * quantity) / 2.0,
            status="open",
        )

    await repository.update_batch_state(
        session,
        batch.id,
        ExecutionBatchState.HEDGED,
        filled_contracts=quantity,
        ended_at=now,
    )
    await repository.update_opportunity_status(session, opportunity.id, OpportunityStatus.SUBMITTED, None)
    return batch


def _execution_legs(
    opportunity: Opportunity,
    poly_quote: object,
    kalshi_quote: object,
) -> list[tuple[Platform, int, Side, float]] | None:
    if opportunity.direction == Direction.POLY_YES_KALSHI_NO:
        if poly_quote.yes_ask is None or kalshi_quote.no_ask is None:
            return None
        return [
            (Platform.POLYMARKET, poly_quote.market_id, Side.BUY_YES, poly_quote.yes_ask),
            (Platform.KALSHI, kalshi_quote.market_id, Side.BUY_NO, kalshi_quote.no_ask),
        ]
    if opportunity.direction == Direction.POLY_NO_KALSHI_YES:
        if poly_quote.no_ask is None or kalshi_quote.yes_ask is None:
            return None
        return [
            (Platform.POLYMARKET, poly_quote.market_id, Side.BUY_NO, poly_quote.no_ask),
            (Platform.KALSHI, kalshi_quote.market_id, Side.BUY_YES, kalshi_quote.yes_ask),
        ]
    return None
