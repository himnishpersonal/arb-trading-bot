"""Tests for enums and structured exceptions."""

from __future__ import annotations

from arb_bot.enums import Direction, OrderStatus, Platform, Side
from arb_bot.exceptions import ApiError, AuthError, ConfigError, RateLimitError


def test_enum_values_match_storage_contract() -> None:
    """Enums persist stable lower-case string values."""
    assert Platform.POLYMARKET.value == "polymarket"
    assert Platform.KALSHI.value == "kalshi"
    assert Side.BUY_YES.value == "buy_yes"
    assert OrderStatus.SUBMITTED.value == "submitted"
    assert Direction.POLY_YES_KALSHI_NO.value == "poly_yes_kalshi_no"


def test_base_exception_preserves_context() -> None:
    """Project exceptions keep structured logging context."""
    error = ConfigError("bad config", context={"field": "DB_PATH"})

    assert str(error) == "bad config"
    assert error.context == {"field": "DB_PATH"}


def test_api_exceptions_include_venue_and_status_code() -> None:
    """API errors include upstream venue metadata."""
    error = ApiError("upstream failed", venue="kalshi", status_code=500, context={"path": "/markets"})

    assert error.venue == "kalshi"
    assert error.status_code == 500
    assert error.context == {"path": "/markets", "venue": "kalshi", "status_code": 500}


def test_api_subclasses_share_context_contract() -> None:
    """Auth and rate-limit exceptions preserve ApiError behavior."""
    auth_error = AuthError("auth failed", venue="polymarket", status_code=403)
    rate_error = RateLimitError("rate limited", venue="kalshi", status_code=429)

    assert auth_error.context["status_code"] == 403
    assert rate_error.context["status_code"] == 429
