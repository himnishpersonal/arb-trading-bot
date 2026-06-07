"""Prometheus metrics for the bot process."""

from __future__ import annotations

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, generate_latest


CYCLES_TOTAL = Counter("arb_bot_cycles_total", "Total trade loop cycles", ["status"])
CYCLE_ERRORS_TOTAL = Counter("arb_bot_cycle_errors_total", "Total trade loop cycle errors")
PAUSED = Gauge("arb_bot_paused", "Whether trading is paused")
BREAKER_TRIPPED = Gauge("arb_bot_breaker_tripped", "Whether the circuit breaker is tripped")
OPEN_POSITIONS = Gauge("arb_bot_open_positions", "Open positions")
TOTAL_EXPOSURE = Gauge("arb_bot_total_exposure", "Total open exposure")
DAILY_REALIZED_PNL = Gauge("arb_bot_daily_realized_pnl", "Daily realized PnL")


def record_cycle(status: str, error: bool) -> None:
    """Record cycle metrics."""
    CYCLES_TOTAL.labels(status=status).inc()
    if error:
        CYCLE_ERRORS_TOTAL.inc()


def set_state_metrics(paused: bool, breaker_tripped: bool) -> None:
    """Record state gauges."""
    PAUSED.set(1 if paused else 0)
    BREAKER_TRIPPED.set(1 if breaker_tripped else 0)


def set_portfolio_metrics(open_positions: int, total_exposure: float, daily_realized_pnl: float) -> None:
    """Record portfolio gauges."""
    OPEN_POSITIONS.set(open_positions)
    TOTAL_EXPOSURE.set(total_exposure)
    DAILY_REALIZED_PNL.set(daily_realized_pnl)


def metrics_response() -> tuple[bytes, str]:
    """Return Prometheus scrape payload and content type."""
    return generate_latest(), CONTENT_TYPE_LATEST
