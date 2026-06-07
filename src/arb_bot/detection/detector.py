"""Read-only arbitrage detection from persisted quotes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from arb_bot.db import repository
from arb_bot.db.models import MarketMatch, MarketQuote, Opportunity
from arb_bot.enums import Direction, OpportunityStatus


@dataclass(frozen=True)
class DetectionConfig:
    """Thresholds and estimates for opportunity detection."""

    min_gross_spread: float
    min_net_edge: float
    estimated_fees: float
    estimated_slippage: float

    @classmethod
    def from_cents(
        cls,
        min_gross_spread_cents: float,
        min_net_edge_cents: float,
        estimated_fee_cents: float,
        estimated_slippage_cents_per_leg: float,
    ) -> "DetectionConfig":
        """Build a config from cent-denominated settings."""
        return cls(
            min_gross_spread=min_gross_spread_cents / 100.0,
            min_net_edge=min_net_edge_cents / 100.0,
            estimated_fees=estimated_fee_cents / 100.0,
            estimated_slippage=(estimated_slippage_cents_per_leg * 2.0) / 100.0,
        )


@dataclass(frozen=True)
class OpportunityCandidate:
    """A detected opportunity before persistence."""

    market_match: MarketMatch
    poly_quote: MarketQuote
    kalshi_quote: MarketQuote
    detected_at: str
    direction: Direction
    gross_cost: float
    gross_spread: float
    estimated_fees: float
    estimated_slippage: float
    net_edge: float


@dataclass(frozen=True)
class DetectionResult:
    """Summary for one detection run."""

    scanned_matches: int
    missing_quotes: int
    candidates: int
    persisted: int


async def scan_confirmed_matches(
    session: AsyncSession,
    config: DetectionConfig,
) -> tuple[list[OpportunityCandidate], DetectionResult]:
    """Scan confirmed matches using the latest persisted quote on each side."""
    matches = await repository.get_confirmed_matches(session)
    candidates: list[OpportunityCandidate] = []
    missing_quotes = 0

    for market_match in matches:
        poly_quote = await repository.get_latest_quote(session, market_match.polymarket_market_id)
        kalshi_quote = await repository.get_latest_quote(session, market_match.kalshi_market_id)
        if poly_quote is None or kalshi_quote is None:
            missing_quotes += 1
            continue
        candidates.extend(detect_opportunities(market_match, poly_quote, kalshi_quote, config))

    return candidates, DetectionResult(
        scanned_matches=len(matches),
        missing_quotes=missing_quotes,
        candidates=len(candidates),
        persisted=0,
    )


def detect_opportunities(
    market_match: MarketMatch,
    poly_quote: MarketQuote,
    kalshi_quote: MarketQuote,
    config: DetectionConfig,
) -> list[OpportunityCandidate]:
    """Detect qualifying binary arbitrage directions for one matched pair."""
    detected_at = datetime.now(UTC).isoformat()
    candidates = [
        _build_candidate(
            market_match,
            poly_quote,
            kalshi_quote,
            detected_at,
            Direction.POLY_YES_KALSHI_NO,
            poly_quote.yes_ask,
            kalshi_quote.no_ask,
            config,
        ),
        _build_candidate(
            market_match,
            poly_quote,
            kalshi_quote,
            detected_at,
            Direction.POLY_NO_KALSHI_YES,
            poly_quote.no_ask,
            kalshi_quote.yes_ask,
            config,
        ),
    ]
    return [candidate for candidate in candidates if candidate is not None]


async def persist_opportunities(
    session: AsyncSession,
    candidates: list[OpportunityCandidate],
) -> DetectionResult:
    """Persist detected opportunities with DETECTED status."""
    persisted = 0
    for candidate in candidates:
        await repository.insert_opportunity(
            session,
            market_match_id=candidate.market_match.id,
            poly_quote_id=candidate.poly_quote.id,
            kalshi_quote_id=candidate.kalshi_quote.id,
            detected_at=candidate.detected_at,
            direction=candidate.direction,
            gross_cost=candidate.gross_cost,
            gross_spread=candidate.gross_spread,
            estimated_fees=candidate.estimated_fees,
            estimated_slippage=candidate.estimated_slippage,
            net_edge=candidate.net_edge,
            recommended_size=None,
            status=OpportunityStatus.DETECTED,
            rejection_reason=None,
        )
        persisted += 1
    await session.commit()
    return DetectionResult(
        scanned_matches=0,
        missing_quotes=0,
        candidates=len(candidates),
        persisted=persisted,
    )


def _build_candidate(
    market_match: MarketMatch,
    poly_quote: MarketQuote,
    kalshi_quote: MarketQuote,
    detected_at: str,
    direction: Direction,
    poly_ask: float | None,
    kalshi_ask: float | None,
    config: DetectionConfig,
) -> OpportunityCandidate | None:
    if poly_ask is None or kalshi_ask is None:
        return None

    gross_cost = poly_ask + kalshi_ask
    gross_spread = 1.0 - gross_cost
    net_edge = gross_spread - config.estimated_fees - config.estimated_slippage
    if gross_spread < config.min_gross_spread or net_edge < config.min_net_edge:
        return None

    return OpportunityCandidate(
        market_match=market_match,
        poly_quote=poly_quote,
        kalshi_quote=kalshi_quote,
        detected_at=detected_at,
        direction=direction,
        gross_cost=gross_cost,
        gross_spread=gross_spread,
        estimated_fees=config.estimated_fees,
        estimated_slippage=config.estimated_slippage,
        net_edge=net_edge,
    )
