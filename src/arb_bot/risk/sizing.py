"""Position sizing and read-only risk gating for detected opportunities."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from math import floor

from sqlalchemy.ext.asyncio import AsyncSession

from arb_bot.db import repository
from arb_bot.db.models import MarketQuote, Opportunity
from arb_bot.enums import Direction, OpportunityStatus


@dataclass(frozen=True)
class RiskConfig:
    """Risk limits for opportunity sizing."""

    max_position_notional: float
    max_total_exposure: float
    max_concurrent_positions: int
    daily_loss_limit: float
    min_orderbook_depth_contracts: int

    @classmethod
    def from_cents(
        cls,
        max_position_notional_cents: int,
        max_total_exposure_cents: int,
        daily_loss_limit_cents: int,
        max_concurrent_positions: int,
        min_orderbook_depth_contracts: int,
    ) -> "RiskConfig":
        """Build risk config from cent-denominated settings."""
        return cls(
            max_position_notional=max_position_notional_cents / 100.0,
            max_total_exposure=max_total_exposure_cents / 100.0,
            daily_loss_limit=daily_loss_limit_cents / 100.0,
            max_concurrent_positions=max_concurrent_positions,
            min_orderbook_depth_contracts=min_orderbook_depth_contracts,
        )


@dataclass(frozen=True)
class RiskDecision:
    """Sizing decision for one opportunity."""

    opportunity_id: int
    approved: bool
    recommended_size: int | None
    reason: str | None


@dataclass(frozen=True)
class RiskRunResult:
    """Summary for a risk evaluation run."""

    evaluated: int
    approved: int
    rejected: int


async def evaluate_detected_opportunities(
    session: AsyncSession,
    config: RiskConfig,
    as_of: date | None = None,
) -> RiskRunResult:
    """Evaluate all currently detected opportunities."""
    opportunities = await repository.get_detected_opportunities(session)
    approved = 0
    rejected = 0
    for opportunity in opportunities:
        decision = await evaluate_opportunity(session, opportunity, config, as_of=as_of)
        if decision.approved:
            await repository.update_opportunity_recommendation(
                session,
                opportunity.id,
                decision.recommended_size,
                OpportunityStatus.DETECTED,
                None,
            )
            approved += 1
        else:
            await repository.update_opportunity_recommendation(
                session,
                opportunity.id,
                None,
                OpportunityStatus.REJECTED,
                decision.reason,
            )
            rejected += 1
    await session.commit()
    return RiskRunResult(evaluated=len(opportunities), approved=approved, rejected=rejected)


async def evaluate_opportunity(
    session: AsyncSession,
    opportunity: Opportunity,
    config: RiskConfig,
    as_of: date | None = None,
) -> RiskDecision:
    """Return a sizing/risk decision for one detected opportunity."""
    if opportunity.status != OpportunityStatus.DETECTED:
        return RiskDecision(opportunity.id, False, None, "not_detected")

    open_positions = await repository.get_open_positions(session)
    if len(open_positions) >= config.max_concurrent_positions:
        return RiskDecision(opportunity.id, False, None, "max_concurrent_positions")

    pnl_date = as_of or datetime.now(UTC).date()
    realized_pnl = await repository.get_daily_realized_pnl(session, pnl_date)
    if realized_pnl <= -config.daily_loss_limit:
        return RiskDecision(opportunity.id, False, None, "daily_loss_limit")

    poly_quote = await repository.get_quote_by_id(session, opportunity.poly_quote_id)
    kalshi_quote = await repository.get_quote_by_id(session, opportunity.kalshi_quote_id)
    if poly_quote is None or kalshi_quote is None:
        return RiskDecision(opportunity.id, False, None, "missing_quote")

    depth = _available_depth(opportunity.direction, poly_quote, kalshi_quote)
    if depth is None:
        return RiskDecision(opportunity.id, False, None, "missing_depth")
    if depth < config.min_orderbook_depth_contracts:
        return RiskDecision(opportunity.id, False, None, "insufficient_depth")

    current_exposure = await repository.get_total_exposure(session)
    remaining_exposure = config.max_total_exposure - current_exposure
    if remaining_exposure <= 0:
        return RiskDecision(opportunity.id, False, None, "no_exposure_capacity")

    per_contract_cost = opportunity.gross_cost
    if per_contract_cost <= 0:
        return RiskDecision(opportunity.id, False, None, "invalid_cost")

    budget = min(config.max_position_notional, remaining_exposure)
    budget_size = floor(budget / per_contract_cost)
    recommended_size = min(depth, budget_size)
    if recommended_size < 1:
        return RiskDecision(opportunity.id, False, None, "size_below_one")

    return RiskDecision(opportunity.id, True, recommended_size, None)


def _available_depth(
    direction: Direction,
    poly_quote: MarketQuote,
    kalshi_quote: MarketQuote,
) -> int | None:
    if direction == Direction.POLY_YES_KALSHI_NO:
        return _min_present(poly_quote.yes_ask_size, kalshi_quote.no_ask_size)
    if direction == Direction.POLY_NO_KALSHI_YES:
        return _min_present(poly_quote.no_ask_size, kalshi_quote.yes_ask_size)
    return None


def _min_present(left: int | None, right: int | None) -> int | None:
    if left is None or right is None:
        return None
    return min(left, right)
