"""Historical opportunity replay over persisted quote snapshots."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from math import floor
from statistics import mean, median

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from arb_bot.db import repository
from arb_bot.db.models import MarketQuote
from arb_bot.detection import DetectionConfig, detect_opportunities
from arb_bot.enums import Direction


@dataclass(frozen=True)
class BacktestConfig:
    """Configuration for historical quote replay."""

    detection: DetectionConfig
    quote_pair_tolerance_sec: float = 5.0
    max_position_notional: float = 25.0
    min_depth_contracts: int = 25
    cooldown_minutes: float = 10.0
    start_at: str | None = None
    end_at: str | None = None


@dataclass
class BacktestReport:
    """Summary metrics for a historical replay."""

    confirmed_matches: int = 0
    matches_with_quotes: int = 0
    missing_quote_matches: int = 0
    quote_snapshots_processed: int = 0
    paired_quote_snapshots: int = 0
    opportunities_detected: int = 0
    paper_trades_executed: int = 0
    simulated_net_pnl: float = 0.0
    deployed_capital: float = 0.0
    max_deployed_capital: float = 0.0
    gross_spreads: list[float] = field(default_factory=list)
    net_edges: list[float] = field(default_factory=list)
    trade_net_edges: list[float] = field(default_factory=list)
    direction_counts: dict[str, int] = field(default_factory=lambda: {direction.value: 0 for direction in Direction})
    rejection_counts: dict[str, int] = field(default_factory=dict)
    first_quote_at: str | None = None
    last_quote_at: str | None = None

    @property
    def average_gross_spread(self) -> float | None:
        """Return the mean gross spread for detected opportunities."""
        return mean(self.gross_spreads) if self.gross_spreads else None

    @property
    def average_net_edge(self) -> float | None:
        """Return the mean net edge for detected opportunities."""
        return mean(self.net_edges) if self.net_edges else None

    @property
    def min_net_edge(self) -> float | None:
        """Return the smallest detected net edge."""
        return min(self.net_edges) if self.net_edges else None

    @property
    def max_net_edge(self) -> float | None:
        """Return the largest detected net edge."""
        return max(self.net_edges) if self.net_edges else None

    @property
    def median_net_edge(self) -> float | None:
        """Return the median detected net edge."""
        return median(self.net_edges) if self.net_edges else None

    @property
    def average_trade_net_edge(self) -> float | None:
        """Return the mean net edge for simulated paper trades."""
        return mean(self.trade_net_edges) if self.trade_net_edges else None

    @property
    def roi_on_deployed_capital(self) -> float | None:
        """Return simulated PnL divided by total deployed entry cost."""
        if self.deployed_capital <= 0:
            return None
        return self.simulated_net_pnl / self.deployed_capital

    @property
    def capital_utilization(self) -> float | None:
        """Return average use of configured per-trade notional capacity."""
        if self.paper_trades_executed <= 0 or self.max_deployed_capital <= 0:
            return None
        return self.deployed_capital / self.max_deployed_capital

    def to_dict(self) -> dict[str, object]:
        """Serialize the report to JSON-safe primitives."""
        return {
            "confirmed_matches": self.confirmed_matches,
            "matches_with_quotes": self.matches_with_quotes,
            "missing_quote_matches": self.missing_quote_matches,
            "quote_snapshots_processed": self.quote_snapshots_processed,
            "paired_quote_snapshots": self.paired_quote_snapshots,
            "opportunities_detected": self.opportunities_detected,
            "paper_trades_executed": self.paper_trades_executed,
            "simulated_net_pnl": self.simulated_net_pnl,
            "deployed_capital": self.deployed_capital,
            "roi_on_deployed_capital": self.roi_on_deployed_capital,
            "capital_utilization": self.capital_utilization,
            "average_gross_spread": self.average_gross_spread,
            "average_net_edge": self.average_net_edge,
            "median_net_edge": self.median_net_edge,
            "min_detected_net_edge": self.min_net_edge,
            "max_detected_net_edge": self.max_net_edge,
            "average_trade_net_edge": self.average_trade_net_edge,
            "direction_counts": self.direction_counts,
            "rejection_counts": self.rejection_counts,
            "first_quote_at": self.first_quote_at,
            "last_quote_at": self.last_quote_at,
        }


async def run_backtest(session: AsyncSession, config: BacktestConfig) -> BacktestReport:
    """Replay historical quotes for confirmed matches and summarize opportunities."""
    report = BacktestReport()
    simulator = PaperTradeSimulator(config)
    matches = await repository.get_confirmed_matches(session)
    report.confirmed_matches = len(matches)

    for market_match in matches:
        poly_quotes = await _get_quotes(session, market_match.polymarket_market_id, config)
        kalshi_quotes = await _get_quotes(session, market_match.kalshi_market_id, config)
        report.quote_snapshots_processed += len(poly_quotes) + len(kalshi_quotes)
        if not poly_quotes or not kalshi_quotes:
            report.missing_quote_matches += 1
            continue
        report.matches_with_quotes += 1
        _record_window(report, poly_quotes[0].captured_at)
        _record_window(report, poly_quotes[-1].captured_at)
        _record_window(report, kalshi_quotes[0].captured_at)
        _record_window(report, kalshi_quotes[-1].captured_at)

        for poly_quote, kalshi_quote in pair_quotes(
            poly_quotes,
            kalshi_quotes,
            tolerance_sec=config.quote_pair_tolerance_sec,
        ):
            report.paired_quote_snapshots += 1
            for candidate in detect_opportunities(market_match, poly_quote, kalshi_quote, config.detection):
                report.opportunities_detected += 1
                report.gross_spreads.append(candidate.gross_spread)
                report.net_edges.append(candidate.net_edge)
                report.direction_counts[candidate.direction.value] += 1
                simulator.evaluate(candidate, report)

    return report


@dataclass(frozen=True)
class SimulatedPaperTrade:
    """A conservative paper execution for one detected locked-in arbitrage."""

    match_id: int
    direction: Direction
    captured_at: str
    contracts: int
    gross_cost_per_contract: float
    entry_cost: float
    net_edge_per_contract: float
    pnl: float


class PaperTradeSimulator:
    """Apply depth, capital, and cooldown constraints to detected opportunities."""

    def __init__(self, config: BacktestConfig) -> None:
        self._config = config
        self._cooldowns: dict[tuple[int, Direction], datetime] = {}
        self.trades: list[SimulatedPaperTrade] = []
        self.rejections: Counter[str] = Counter()

    def evaluate(self, candidate: object, report: BacktestReport) -> SimulatedPaperTrade | None:
        """Evaluate one candidate and update report metrics."""
        direction = candidate.direction
        match_id = candidate.market_match.id
        captured_at = max(candidate.poly_quote.captured_at, candidate.kalshi_quote.captured_at)
        captured_time = _parse_iso(captured_at)

        cooldown_key = (match_id, direction)
        last_trade_at = self._cooldowns.get(cooldown_key)
        if last_trade_at is not None and captured_time - last_trade_at < timedelta(minutes=self._config.cooldown_minutes):
            return self._reject("cooldown", report)

        depth = _available_depth(candidate.poly_quote, candidate.kalshi_quote, direction)
        if depth < self._config.min_depth_contracts:
            return self._reject("insufficient_depth", report)

        if candidate.net_edge <= 0:
            return self._reject("non_positive_net_edge", report)

        if candidate.gross_cost <= 0:
            return self._reject("invalid_gross_cost", report)

        max_contracts_by_capital = floor(self._config.max_position_notional / candidate.gross_cost)
        if max_contracts_by_capital <= 0:
            return self._reject("capital_limit", report)

        contracts = min(depth, max_contracts_by_capital)
        if contracts <= 0:
            return self._reject("zero_contracts", report)

        entry_cost = contracts * candidate.gross_cost
        pnl = contracts * (1.0 - candidate.gross_cost - candidate.estimated_fees - candidate.estimated_slippage)
        trade = SimulatedPaperTrade(
            match_id=match_id,
            direction=direction,
            captured_at=captured_at,
            contracts=contracts,
            gross_cost_per_contract=candidate.gross_cost,
            entry_cost=entry_cost,
            net_edge_per_contract=candidate.net_edge,
            pnl=pnl,
        )
        self.trades.append(trade)
        self._cooldowns[cooldown_key] = captured_time

        report.paper_trades_executed += 1
        report.simulated_net_pnl += pnl
        report.deployed_capital += entry_cost
        report.max_deployed_capital += self._config.max_position_notional
        report.trade_net_edges.append(candidate.net_edge)
        return trade

    def _reject(self, reason: str, report: BacktestReport) -> None:
        self.rejections[reason] += 1
        report.rejection_counts = dict(self.rejections)
        return None


def pair_quotes(
    left_quotes: list[MarketQuote],
    right_quotes: list[MarketQuote],
    tolerance_sec: float,
) -> list[tuple[MarketQuote, MarketQuote]]:
    """Pair each left quote with the nearest right quote inside the tolerance."""
    pairs: list[tuple[MarketQuote, MarketQuote]] = []
    right_index = 0
    for left_quote in left_quotes:
        left_time = _parse_iso(left_quote.captured_at)
        while right_index + 1 < len(right_quotes):
            current_delta = abs((_parse_iso(right_quotes[right_index].captured_at) - left_time).total_seconds())
            next_delta = abs((_parse_iso(right_quotes[right_index + 1].captured_at) - left_time).total_seconds())
            if next_delta > current_delta:
                break
            right_index += 1

        right_quote = right_quotes[right_index]
        delta = abs((_parse_iso(right_quote.captured_at) - left_time).total_seconds())
        if delta <= tolerance_sec:
            pairs.append((left_quote, right_quote))
    return pairs


def _available_depth(poly_quote: MarketQuote, kalshi_quote: MarketQuote, direction: Direction) -> int:
    if direction == Direction.POLY_YES_KALSHI_NO:
        sizes = (poly_quote.yes_ask_size, kalshi_quote.no_ask_size)
    else:
        sizes = (poly_quote.no_ask_size, kalshi_quote.yes_ask_size)
    if sizes[0] is None or sizes[1] is None:
        return 0
    return min(sizes)


async def _get_quotes(session: AsyncSession, market_id: int, config: BacktestConfig) -> list[MarketQuote]:
    statement = select(MarketQuote).where(MarketQuote.market_id == market_id)
    if config.start_at:
        statement = statement.where(MarketQuote.captured_at >= config.start_at)
    if config.end_at:
        statement = statement.where(MarketQuote.captured_at <= config.end_at)
    result = await session.execute(statement.order_by(MarketQuote.captured_at, MarketQuote.id))
    return list(result.scalars().all())


def _record_window(report: BacktestReport, captured_at: str) -> None:
    if report.first_quote_at is None or captured_at < report.first_quote_at:
        report.first_quote_at = captured_at
    if report.last_quote_at is None or captured_at > report.last_quote_at:
        report.last_quote_at = captured_at


def _parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
