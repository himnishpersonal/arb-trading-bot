"""Tests for SQLAlchemy model metadata."""

from __future__ import annotations

from arb_bot.db.base import Base
from arb_bot.db.models import Balance, Market, MarketMatch, Venue


def test_metadata_contains_expected_tables() -> None:
    """All planned Phase 1 tables are registered on SQLAlchemy metadata."""
    expected_tables = {
        "venues",
        "markets",
        "market_quotes",
        "market_matches",
        "opportunities",
        "execution_batches",
        "orders",
        "fills",
        "positions",
        "position_legs",
        "pnl_snapshots",
        "balances",
        "bot_heartbeats",
        "bot_cycle_logs",
    }

    assert expected_tables.issubset(Base.metadata.tables)


def test_unique_constraints_exist() -> None:
    """Core uniqueness constraints exist on the ORM metadata."""
    market_constraints = {tuple(constraint.columns.keys()) for constraint in Market.__table__.constraints}
    match_constraints = {tuple(constraint.columns.keys()) for constraint in MarketMatch.__table__.constraints}
    balance_constraints = {tuple(constraint.columns.keys()) for constraint in Balance.__table__.constraints}

    assert ("venue_id", "external_market_id") in market_constraints
    assert ("polymarket_market_id", "kalshi_market_id") in match_constraints
    assert ("venue_id",) in balance_constraints


def test_venue_enum_column_stores_string_values() -> None:
    """Platform enum values are configured for string persistence."""
    enum_values = set(Venue.__table__.c.code.type.enums)

    assert enum_values == {"polymarket", "kalshi"}
