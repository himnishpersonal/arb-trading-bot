"""SQLAlchemy ORM models for the arbitrage bot."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Enum as SAEnum
from sqlalchemy import Float, ForeignKey, Integer, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from arb_bot.db.base import Base, TimestampMixin
from arb_bot.enums import (
    Direction,
    ExecutionBatchState,
    MatchStatus,
    MarketStatus,
    OpportunityStatus,
    OrderStatus,
    OrderType,
    Platform,
    PositionStatus,
    Side,
)


def _string_enum(enum_cls: type[Any]) -> SAEnum:
    """Build a SQLAlchemy enum that persists Python enum string values."""
    return SAEnum(
        enum_cls,
        values_callable=lambda enum_type: [member.value for member in enum_type],
        native_enum=False,
        validate_strings=True,
    )


class Venue(TimestampMixin, Base):
    """Static metadata for a trading venue."""

    __tablename__ = "venues"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[Platform] = mapped_column(_string_enum(Platform), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)

    markets: Mapped[list["Market"]] = relationship(back_populates="venue")
    balances: Mapped[list["Balance"]] = relationship(back_populates="venue")
    orders: Mapped[list["Order"]] = relationship(back_populates="venue")
    position_legs: Mapped[list["PositionLeg"]] = relationship(back_populates="venue")

    def __repr__(self) -> str:
        return f"Venue(id={self.id!r}, code={self.code.value!r})"


class Market(TimestampMixin, Base):
    """Canonical market metadata normalized across venues."""

    __tablename__ = "markets"
    __table_args__ = (
        UniqueConstraint("venue_id", "external_market_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    venue_id: Mapped[int] = mapped_column(ForeignKey("venues.id", ondelete="CASCADE"), nullable=False)
    external_market_id: Mapped[str] = mapped_column(Text, nullable=False)
    event_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    subtitle: Mapped[str | None] = mapped_column(Text, nullable=True)
    rules_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    outcome_yes_label: Mapped[str] = mapped_column(Text, nullable=False)
    outcome_no_label: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str | None] = mapped_column(Text, nullable=True)
    close_time: Mapped[str] = mapped_column(Text, nullable=False)
    resolve_time: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[MarketStatus] = mapped_column(_string_enum(MarketStatus), nullable=False)
    last_seen_at: Mapped[str] = mapped_column(Text, nullable=False)

    venue: Mapped["Venue"] = relationship(back_populates="markets")
    quotes: Mapped[list["MarketQuote"]] = relationship(back_populates="market")
    orders: Mapped[list["Order"]] = relationship(back_populates="market")
    polymarket_matches: Mapped[list["MarketMatch"]] = relationship(
        back_populates="polymarket_market",
        foreign_keys="MarketMatch.polymarket_market_id",
    )
    kalshi_matches: Mapped[list["MarketMatch"]] = relationship(
        back_populates="kalshi_market",
        foreign_keys="MarketMatch.kalshi_market_id",
    )
    position_legs: Mapped[list["PositionLeg"]] = relationship(back_populates="market")

    def __repr__(self) -> str:
        return f"Market(id={self.id!r}, external_market_id={self.external_market_id!r})"


class MarketQuote(Base):
    """Point-in-time quote and top-of-book snapshot for a market."""

    __tablename__ = "market_quotes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    market_id: Mapped[int] = mapped_column(ForeignKey("markets.id", ondelete="CASCADE"), nullable=False)
    captured_at: Mapped[str] = mapped_column(Text, nullable=False)
    yes_bid: Mapped[float | None] = mapped_column(Float, nullable=True)
    yes_ask: Mapped[float | None] = mapped_column(Float, nullable=True)
    no_bid: Mapped[float | None] = mapped_column(Float, nullable=True)
    no_ask: Mapped[float | None] = mapped_column(Float, nullable=True)
    yes_bid_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    yes_ask_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    no_bid_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    no_ask_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_trade_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume_24h: Mapped[float | None] = mapped_column(Float, nullable=True)
    open_interest: Mapped[float | None] = mapped_column(Float, nullable=True)

    market: Mapped["Market"] = relationship(back_populates="quotes")
    polymarket_opportunities: Mapped[list["Opportunity"]] = relationship(
        back_populates="poly_quote",
        foreign_keys="Opportunity.poly_quote_id",
    )
    kalshi_opportunities: Mapped[list["Opportunity"]] = relationship(
        back_populates="kalshi_quote",
        foreign_keys="Opportunity.kalshi_quote_id",
    )

    def __repr__(self) -> str:
        return f"MarketQuote(id={self.id!r}, market_id={self.market_id!r})"


class MarketMatch(TimestampMixin, Base):
    """Confirmed or candidate mapping between Polymarket and Kalshi markets."""

    __tablename__ = "market_matches"
    __table_args__ = (
        UniqueConstraint("polymarket_market_id", "kalshi_market_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    polymarket_market_id: Mapped[int] = mapped_column(
        ForeignKey("markets.id", ondelete="CASCADE"),
        nullable=False,
    )
    kalshi_market_id: Mapped[int] = mapped_column(ForeignKey("markets.id", ondelete="CASCADE"), nullable=False)
    similarity_score: Mapped[float] = mapped_column(Float, nullable=False)
    rule_overlap_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    match_status: Mapped[MatchStatus] = mapped_column(
        _string_enum(MatchStatus),
        nullable=False,
        default=MatchStatus.CANDIDATE,
    )
    review_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    polymarket_market: Mapped["Market"] = relationship(
        back_populates="polymarket_matches",
        foreign_keys=[polymarket_market_id],
    )
    kalshi_market: Mapped["Market"] = relationship(
        back_populates="kalshi_matches",
        foreign_keys=[kalshi_market_id],
    )
    opportunities: Mapped[list["Opportunity"]] = relationship(back_populates="market_match")
    positions: Mapped[list["Position"]] = relationship(back_populates="market_match")

    def __repr__(self) -> str:
        return f"MarketMatch(id={self.id!r}, polymarket_market_id={self.polymarket_market_id!r})"


class Opportunity(Base):
    """Detected arbitrage opportunity between matched markets."""

    __tablename__ = "opportunities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    market_match_id: Mapped[int] = mapped_column(
        ForeignKey("market_matches.id", ondelete="CASCADE"),
        nullable=False,
    )
    poly_quote_id: Mapped[int | None] = mapped_column(
        ForeignKey("market_quotes.id", ondelete="SET NULL"),
        nullable=True,
    )
    kalshi_quote_id: Mapped[int | None] = mapped_column(
        ForeignKey("market_quotes.id", ondelete="SET NULL"),
        nullable=True,
    )
    detected_at: Mapped[str] = mapped_column(Text, nullable=False)
    direction: Mapped[Direction] = mapped_column(_string_enum(Direction), nullable=False)
    gross_cost: Mapped[float] = mapped_column(Float, nullable=False)
    gross_spread: Mapped[float] = mapped_column(Float, nullable=False)
    estimated_fees: Mapped[float] = mapped_column(Float, nullable=False)
    estimated_slippage: Mapped[float] = mapped_column(Float, nullable=False)
    net_edge: Mapped[float] = mapped_column(Float, nullable=False)
    recommended_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[OpportunityStatus] = mapped_column(
        _string_enum(OpportunityStatus),
        nullable=False,
        default=OpportunityStatus.DETECTED,
    )
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    market_match: Mapped["MarketMatch"] = relationship(back_populates="opportunities")
    poly_quote: Mapped["MarketQuote | None"] = relationship(
        back_populates="polymarket_opportunities",
        foreign_keys=[poly_quote_id],
    )
    kalshi_quote: Mapped["MarketQuote | None"] = relationship(
        back_populates="kalshi_opportunities",
        foreign_keys=[kalshi_quote_id],
    )
    execution_batches: Mapped[list["ExecutionBatch"]] = relationship(back_populates="opportunity")

    def __repr__(self) -> str:
        return f"Opportunity(id={self.id!r}, market_match_id={self.market_match_id!r})"


class ExecutionBatch(Base):
    """Lifecycle record for a paired execution attempt."""

    __tablename__ = "execution_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    opportunity_id: Mapped[int] = mapped_column(
        ForeignKey("opportunities.id", ondelete="CASCADE"),
        nullable=False,
    )
    batch_uuid: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    state: Mapped[ExecutionBatchState] = mapped_column(_string_enum(ExecutionBatchState), nullable=False)
    target_contracts: Mapped[int] = mapped_column(Integer, nullable=False)
    filled_contracts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[str] = mapped_column(Text, nullable=False)
    ended_at: Mapped[str | None] = mapped_column(Text, nullable=True)

    opportunity: Mapped["Opportunity"] = relationship(back_populates="execution_batches")
    orders: Mapped[list["Order"]] = relationship(back_populates="execution_batch")
    positions: Mapped[list["Position"]] = relationship(back_populates="execution_batch")

    def __repr__(self) -> str:
        return f"ExecutionBatch(id={self.id!r}, batch_uuid={self.batch_uuid!r})"


class Order(Base):
    """Venue order belonging to a paired execution batch."""

    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    execution_batch_id: Mapped[int] = mapped_column(
        ForeignKey("execution_batches.id", ondelete="CASCADE"),
        nullable=False,
    )
    venue_id: Mapped[int] = mapped_column(ForeignKey("venues.id", ondelete="RESTRICT"), nullable=False)
    market_id: Mapped[int] = mapped_column(ForeignKey("markets.id", ondelete="RESTRICT"), nullable=False)
    external_order_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    client_order_id: Mapped[str] = mapped_column(Text, nullable=False)
    side: Mapped[Side] = mapped_column(_string_enum(Side), nullable=False)
    order_type: Mapped[OrderType] = mapped_column(_string_enum(OrderType), nullable=False)
    price: Mapped[float] = mapped_column(Float, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    filled_quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    avg_fill_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[OrderStatus] = mapped_column(_string_enum(OrderStatus), nullable=False)
    submitted_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[str] = mapped_column(Text, nullable=False)

    execution_batch: Mapped["ExecutionBatch"] = relationship(back_populates="orders")
    venue: Mapped["Venue"] = relationship(back_populates="orders")
    market: Mapped["Market"] = relationship(back_populates="orders")
    fills: Mapped[list["Fill"]] = relationship(back_populates="order")

    def __repr__(self) -> str:
        return f"Order(id={self.id!r}, client_order_id={self.client_order_id!r})"


class Fill(Base):
    """Execution fill associated with a venue order."""

    __tablename__ = "fills"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), nullable=False)
    external_fill_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    fill_time: Mapped[str] = mapped_column(Text, nullable=False)
    price: Mapped[float] = mapped_column(Float, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    fee: Mapped[float] = mapped_column(Float, nullable=False)
    liquidity_role: Mapped[str | None] = mapped_column(Text, nullable=True)

    order: Mapped["Order"] = relationship(back_populates="fills")

    def __repr__(self) -> str:
        return f"Fill(id={self.id!r}, order_id={self.order_id!r})"


class Position(Base):
    """Tracked paired position opened from an execution batch."""

    __tablename__ = "positions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    execution_batch_id: Mapped[int] = mapped_column(
        ForeignKey("execution_batches.id", ondelete="CASCADE"),
        nullable=False,
    )
    market_match_id: Mapped[int] = mapped_column(
        ForeignKey("market_matches.id", ondelete="CASCADE"),
        nullable=False,
    )
    direction: Mapped[Direction] = mapped_column(_string_enum(Direction), nullable=False)
    contracts: Mapped[int] = mapped_column(Integer, nullable=False)
    entry_cost: Mapped[float] = mapped_column(Float, nullable=False)
    max_payout: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[PositionStatus] = mapped_column(_string_enum(PositionStatus), nullable=False)
    opened_at: Mapped[str] = mapped_column(Text, nullable=False)
    closed_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    realized_pnl: Mapped[float | None] = mapped_column(Float, nullable=True)

    execution_batch: Mapped["ExecutionBatch"] = relationship(back_populates="positions")
    market_match: Mapped["MarketMatch"] = relationship(back_populates="positions")
    legs: Mapped[list["PositionLeg"]] = relationship(back_populates="position")

    def __repr__(self) -> str:
        return f"Position(id={self.id!r}, execution_batch_id={self.execution_batch_id!r})"


class PositionLeg(Base):
    """Venue-specific component of a paired position."""

    __tablename__ = "position_legs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    position_id: Mapped[int] = mapped_column(ForeignKey("positions.id", ondelete="CASCADE"), nullable=False)
    venue_id: Mapped[int] = mapped_column(ForeignKey("venues.id", ondelete="RESTRICT"), nullable=False)
    market_id: Mapped[int] = mapped_column(ForeignKey("markets.id", ondelete="RESTRICT"), nullable=False)
    side: Mapped[Side] = mapped_column(_string_enum(Side), nullable=False)
    contracts: Mapped[int] = mapped_column(Integer, nullable=False)
    avg_entry_price: Mapped[float] = mapped_column(Float, nullable=False)
    fees_paid: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)

    position: Mapped["Position"] = relationship(back_populates="legs")
    venue: Mapped["Venue"] = relationship(back_populates="position_legs")
    market: Mapped["Market"] = relationship(back_populates="position_legs")

    def __repr__(self) -> str:
        return f"PositionLeg(id={self.id!r}, position_id={self.position_id!r})"


class PnlSnapshot(Base):
    """Portfolio-level P&L snapshot."""

    __tablename__ = "pnl_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    snapshot_time: Mapped[str] = mapped_column(Text, nullable=False)
    realized_pnl: Mapped[float] = mapped_column(Float, nullable=False)
    unrealized_pnl: Mapped[float] = mapped_column(Float, nullable=False)
    fees_paid_total: Mapped[float] = mapped_column(Float, nullable=False)
    gross_exposure: Mapped[float] = mapped_column(Float, nullable=False)
    net_exposure: Mapped[float] = mapped_column(Float, nullable=False)

    def __repr__(self) -> str:
        return f"PnlSnapshot(id={self.id!r}, snapshot_time={self.snapshot_time!r})"


class Balance(Base):
    """Latest venue balance snapshot."""

    __tablename__ = "balances"
    __table_args__ = (
        UniqueConstraint("venue_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    venue_id: Mapped[int] = mapped_column(ForeignKey("venues.id", ondelete="CASCADE"), nullable=False)
    captured_at: Mapped[str] = mapped_column(Text, nullable=False)
    cash_available: Mapped[float] = mapped_column(Float, nullable=False)
    cash_reserved: Mapped[float] = mapped_column(Float, nullable=False)
    position_value: Mapped[float | None] = mapped_column(Float, nullable=True)

    venue: Mapped["Venue"] = relationship(back_populates="balances")

    def __repr__(self) -> str:
        return f"Balance(id={self.id!r}, venue_id={self.venue_id!r})"


class BotHeartbeat(Base):
    """Periodic health record written by long-running services."""

    __tablename__ = "bot_heartbeats"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    service_name: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)

    def __repr__(self) -> str:
        return f"BotHeartbeat(id={self.id!r}, service_name={self.service_name!r})"


class BotCycleLog(Base):
    """Per-cycle summary written by the continuous trade loop."""

    __tablename__ = "bot_cycle_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cycle_started_at: Mapped[str] = mapped_column(Text, nullable=False)
    cycle_ended_at: Mapped[str] = mapped_column(Text, nullable=False)
    duration_ms: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    paused: Mapped[int] = mapped_column(Integer, nullable=False)
    breaker_tripped: Mapped[int] = mapped_column(Integer, nullable=False)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False)
    markets_persisted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    matches_persisted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    opportunities_persisted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    opportunities_sized: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    opportunities_executed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    def __repr__(self) -> str:
        return f"BotCycleLog(id={self.id!r}, status={self.status!r})"
