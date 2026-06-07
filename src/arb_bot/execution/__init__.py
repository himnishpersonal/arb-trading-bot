"""Execution helpers."""

from arb_bot.config import Settings
from arb_bot.execution.paper import PaperExecutionResult, execute_sized_opportunities, execute_opportunity

__all__ = [
    "PaperExecutionResult",
    "execute_opportunity",
    "execute_sized_opportunities",
    "get_executor_name",
]


def get_executor_name(settings: Settings) -> str:
    """Return the configured executor name or fail clearly for unsupported live mode."""
    if settings.LIVE_TRADING:
        raise RuntimeError("LIVE_TRADING=true is not supported until a live executor is implemented")
    return "paper"
