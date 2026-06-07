"""Shared mutable runtime state for the bot process."""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from datetime import UTC, datetime


@dataclass(frozen=True)
class CycleStats:
    """Summary of the latest trade-loop cycle."""

    cycle_started_at: str
    cycle_ended_at: str
    duration_ms: float
    status: str
    markets_persisted: int = 0
    matches_persisted: int = 0
    opportunities_persisted: int = 0
    opportunities_sized: int = 0
    opportunities_executed: int = 0
    error_message: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Return JSON-safe stats."""
        return asdict(self)


class SharedBotState:
    """All mutable process-level bot state."""

    def __init__(self, mode: str = "paper") -> None:
        """Initialize shared state."""
        self._lock = asyncio.Lock()
        self.mode = mode
        self.paused = False
        self.shutdown_requested = False
        self.breaker_tripped = False
        self.breaker_reason: str | None = None
        self.consecutive_failures = 0
        self.last_heartbeat: str | None = None
        self.last_cycle: CycleStats | None = None

    async def snapshot(self) -> dict[str, object]:
        """Return a consistent snapshot of the shared state."""
        async with self._lock:
            return {
                "mode": self.mode,
                "paused": self.paused,
                "shutdown_requested": self.shutdown_requested,
                "breaker_tripped": self.breaker_tripped,
                "breaker_reason": self.breaker_reason,
                "consecutive_failures": self.consecutive_failures,
                "last_heartbeat": self.last_heartbeat,
                "last_cycle": self.last_cycle.to_dict() if self.last_cycle else None,
            }

    async def pause(self) -> None:
        """Pause trading stages."""
        async with self._lock:
            self.paused = True

    async def resume(self) -> bool:
        """Resume trading stages only when the breaker is clear."""
        async with self._lock:
            if self.breaker_tripped:
                return False
            self.paused = False
            return True

    async def request_shutdown(self) -> None:
        """Mark the process for shutdown."""
        async with self._lock:
            self.shutdown_requested = True

    async def update_heartbeat(self, timestamp: str | None = None) -> None:
        """Store the latest heartbeat timestamp."""
        async with self._lock:
            self.last_heartbeat = timestamp or datetime.now(UTC).isoformat()

    async def update_cycle(self, stats: CycleStats) -> None:
        """Store the latest cycle stats."""
        async with self._lock:
            self.last_cycle = stats

    async def record_success(self) -> None:
        """Reset failure count after a successful trading cycle."""
        async with self._lock:
            self.consecutive_failures = 0

    async def record_failure(self) -> int:
        """Increment and return the consecutive failure count."""
        async with self._lock:
            self.consecutive_failures += 1
            return self.consecutive_failures

    async def trip_breaker(self, reason: str) -> None:
        """Trip the circuit breaker."""
        async with self._lock:
            self.breaker_tripped = True
            self.breaker_reason = reason
            self.paused = True

    async def reset_breaker(self) -> None:
        """Reset circuit breaker state and failure count."""
        async with self._lock:
            self.breaker_tripped = False
            self.breaker_reason = None
            self.consecutive_failures = 0
