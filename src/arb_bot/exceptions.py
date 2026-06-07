"""Structured exception hierarchy for the arbitrage bot."""

from __future__ import annotations

from typing import Any


class ArbBotError(Exception):
    """Base exception for all arbitrage bot failures."""

    def __init__(self, message: str, context: dict[str, Any] | None = None) -> None:
        """Initialize the exception with a message and logging context."""
        super().__init__(message)
        self.message = message
        self.context = context or {}


class ConfigError(ArbBotError):
    """Raised when required configuration is missing or invalid."""


class ApiError(ArbBotError):
    """Raised when an upstream venue API request fails."""

    def __init__(
        self,
        message: str,
        venue: str,
        status_code: int | None = None,
        context: dict[str, Any] | None = None,
    ) -> None:
        """Initialize the API error with venue metadata."""
        merged_context = dict(context or {})
        merged_context["venue"] = venue
        merged_context["status_code"] = status_code
        super().__init__(message=message, context=merged_context)
        self.venue = venue
        self.status_code = status_code


class RateLimitError(ApiError):
    """Raised when a venue responds with HTTP 429."""


class AuthError(ApiError):
    """Raised when a venue responds with HTTP 401 or 403."""


class OrderError(ArbBotError):
    """Raised when order placement or cancellation fails."""


class LegFailureError(ArbBotError):
    """Raised when one leg fills and the paired leg fails."""


class HedgeFailureError(ArbBotError):
    """Raised when leg recovery also fails after a broken execution."""


class MatchingError(ArbBotError):
    """Raised when market matching or embedding scoring fails."""


class StalePriceError(ArbBotError):
    """Raised when a quote is older than the configured freshness window."""


class InsufficientEdgeError(ArbBotError):
    """Raised when an opportunity does not clear edge thresholds."""


class ExposureBreachError(ArbBotError):
    """Raised when a trade would exceed a configured risk limit."""
