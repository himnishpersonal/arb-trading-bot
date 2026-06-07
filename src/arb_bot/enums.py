"""Domain enumerations for the arbitrage bot."""

from __future__ import annotations

from enum import Enum


class Platform(str, Enum):
    """Supported prediction market platforms."""

    POLYMARKET = "polymarket"
    KALSHI = "kalshi"


class Side(str, Enum):
    """Supported order directions by outcome."""

    BUY_YES = "buy_yes"
    BUY_NO = "buy_no"
    SELL_YES = "sell_yes"
    SELL_NO = "sell_no"


class OrderStatus(str, Enum):
    """Lifecycle states for an order."""

    CREATED = "created"
    SUBMITTED = "submitted"
    OPEN = "open"
    PARTIAL = "partial"
    FILLED = "filled"
    CANCELED = "canceled"
    REJECTED = "rejected"


class OrderType(str, Enum):
    """Supported order instruction types."""

    LIMIT = "limit"
    MARKETABLE_LIMIT = "marketable_limit"


class MarketStatus(str, Enum):
    """Lifecycle states for a market."""

    OPEN = "open"
    CLOSED = "closed"
    SETTLED = "settled"
    INACTIVE = "inactive"


class MatchStatus(str, Enum):
    """Status of a cross-platform market match."""

    CANDIDATE = "candidate"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


class OpportunityStatus(str, Enum):
    """Lifecycle states for a detected opportunity."""

    DETECTED = "detected"
    REJECTED = "rejected"
    SUBMITTED = "submitted"
    EXPIRED = "expired"


class PositionStatus(str, Enum):
    """Lifecycle states for a position."""

    OPEN = "open"
    SETTLED = "settled"
    UNWOUND = "unwound"
    BROKEN = "broken"


class ExecutionBatchState(str, Enum):
    """Lifecycle states for a two-leg execution batch."""

    PENDING = "pending"
    SUBMITTING = "submitting"
    PARTIAL = "partial"
    FILLED = "filled"
    HEDGED = "hedged"
    FAILED = "failed"
    CANCELED = "canceled"


class Direction(str, Enum):
    """Arbitrage directions across Polymarket and Kalshi."""

    POLY_YES_KALSHI_NO = "poly_yes_kalshi_no"
    POLY_NO_KALSHI_YES = "poly_no_kalshi_yes"
