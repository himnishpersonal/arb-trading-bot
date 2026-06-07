"""Continuous async trade loop."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from time import perf_counter
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from arb_bot.clients.kalshi import KalshiClient
from arb_bot.clients.polymarket import PolymarketClient
from arb_bot.api.metrics import record_cycle, set_state_metrics
from arb_bot.config import Settings, get_settings
from arb_bot.db import repository
from arb_bot.db.engine import AsyncSessionLocal
from arb_bot.detection import DetectionConfig, persist_opportunities, scan_confirmed_matches
from arb_bot.enums import Platform
from arb_bot.execution import execute_sized_opportunities
from arb_bot.ingestion.poller import poll_all_scoped_once
from arb_bot.matching import find_candidate_matches, persist_candidate_matches
from arb_bot.risk import RiskConfig, evaluate_detected_opportunities
from arb_bot.runtime.circuit_breaker import (
    record_cycle_failure,
    record_cycle_success,
    trip_if_daily_loss_exceeded,
)
from arb_bot.runtime.logging import log_json
from arb_bot.runtime.state import CycleStats, SharedBotState


class TradeLoopRunner:
    """Run the full trading pipeline repeatedly."""

    def __init__(
        self,
        state: SharedBotState,
        settings: Settings | None = None,
        session_factory: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
        kalshi_client: Any | None = None,
        polymarket_client: Any | None = None,
        sleep: Callable[[float], Any] = asyncio.sleep,
    ) -> None:
        """Initialize the loop runner."""
        self.state = state
        self.settings = settings or get_settings()
        if self.settings.LIVE_TRADING:
            raise RuntimeError("LIVE_TRADING=true is not supported until a live executor is implemented")
        if self.settings.trade_loop_scope_mode == "fixed" and (
            not self.settings.polymarket_market_ids and not self.settings.kalshi_market_ids
        ):
            raise RuntimeError(
                "TRADE_LOOP_SCOPE_MODE=fixed requires POLYMARKET_MARKET_IDS or KALSHI_MARKET_IDS",
            )
        self.session_factory = session_factory
        self.kalshi_client = kalshi_client
        self.polymarket_client = polymarket_client
        self._owns_kalshi_client = kalshi_client is None
        self._sleep = sleep
        self._stopped = False

    async def stop(self) -> None:
        """Request loop stop and close owned clients."""
        self._stopped = True
        await self.state.request_shutdown()
        if self._owns_kalshi_client and self.kalshi_client is not None:
            await self.kalshi_client.close()

    async def run_forever(self) -> None:
        """Run cycles until stopped or shutdown is requested."""
        while not self._stopped:
            snapshot = await self.state.snapshot()
            if snapshot["shutdown_requested"]:
                break
            started = perf_counter()
            await self.run_once()
            elapsed = perf_counter() - started
            await self._sleep(max(0.0, self.settings.trade_loop_interval_sec - elapsed))

    async def run_once(self) -> CycleStats:
        """Run one pipeline cycle."""
        cycle_started_at = datetime.now(UTC).isoformat()
        started = perf_counter()
        counters = {
            "markets_persisted": 0,
            "matches_persisted": 0,
            "opportunities_persisted": 0,
            "opportunities_sized": 0,
            "opportunities_executed": 0,
        }
        status = "ok"
        error_message: str | None = None

        try:
            async with self.session_factory() as session:
                state_snapshot = await self.state.snapshot()
                if state_snapshot["paused"] or state_snapshot["breaker_tripped"]:
                    status = "paused" if state_snapshot["paused"] else "breaker_tripped"
                else:
                    await trip_if_daily_loss_exceeded(
                        self.state,
                        session,
                        self.settings.DAILY_LOSS_LIMIT_CENTS / 100.0,
                    )
                    state_snapshot = await self.state.snapshot()
                    if state_snapshot["breaker_tripped"]:
                        status = "breaker_tripped"
                    else:
                        counters = await self._run_pipeline(session)
                        await record_cycle_success(self.state)

                await repository.write_heartbeat(session, "trade_loop", status, error_message)
                await session.commit()
        except Exception as exc:  # noqa: BLE001 - top-level loop must record and continue.
            status = "error"
            error_message = str(exc)
            async with self.session_factory() as session:
                await record_cycle_failure(
                    self.state,
                    self.settings.CIRCUIT_BREAKER_MAX_FAILURES,
                    error_message,
                )
                await repository.write_heartbeat(session, "trade_loop", status, error_message)
                await session.commit()

        cycle_ended_at = datetime.now(UTC).isoformat()
        duration_ms = (perf_counter() - started) * 1000.0
        snapshot = await self.state.snapshot()
        stats = CycleStats(
            cycle_started_at=cycle_started_at,
            cycle_ended_at=cycle_ended_at,
            duration_ms=duration_ms,
            status=status,
            error_message=error_message,
            **counters,
        )
        await self.state.update_heartbeat(cycle_ended_at)
        await self.state.update_cycle(stats)
        await self._write_cycle_log(stats, snapshot)
        record_cycle(status, error_message is not None)
        set_state_metrics(bool(snapshot["paused"]), bool(snapshot["breaker_tripped"]))
        log_json({"event": "trade_loop_cycle", **stats.to_dict()})
        return stats

    async def _run_pipeline(self, session: AsyncSession) -> dict[str, int]:
        kalshi_client = self.kalshi_client or KalshiClient(settings=self.settings)
        polymarket_client = self.polymarket_client or PolymarketClient(settings=self.settings)
        if self.kalshi_client is None:
            self.kalshi_client = kalshi_client

        ingestion = await poll_all_scoped_once(
            session,
            kalshi_client,
            polymarket_client,
            limit=self.settings.TRADE_LOOP_MARKET_LIMIT,
            scope_mode=self.settings.trade_loop_scope_mode,
            kalshi_market_ids=self.settings.kalshi_market_ids,
            polymarket_market_ids=self.settings.polymarket_market_ids,
        )
        markets_persisted = sum(result.persisted for result in ingestion.values())
        configured_matches = await self._confirm_configured_matches(session)

        match_candidates = await find_candidate_matches(
            session,
            min_similarity=self.settings.MATCH_MIN_SIMILARITY,
            limit=self.settings.TRADE_LOOP_MARKET_LIMIT,
        )
        match_result = await persist_candidate_matches(session, match_candidates)

        detection_config = DetectionConfig.from_cents(
            self.settings.MIN_GROSS_SPREAD_CENTS,
            self.settings.MIN_NET_EDGE_CENTS,
            self.settings.ESTIMATED_FEE_CENTS,
            self.settings.MAX_LEG_SLIPPAGE_CENTS,
        )
        opportunity_candidates, _ = await scan_confirmed_matches(session, detection_config)
        opportunity_result = await persist_opportunities(session, opportunity_candidates)

        risk_config = RiskConfig.from_cents(
            self.settings.MAX_POSITION_NOTIONAL_CENTS,
            self.settings.MAX_TOTAL_EXPOSURE_CENTS,
            self.settings.DAILY_LOSS_LIMIT_CENTS,
            self.settings.MAX_CONCURRENT_POSITIONS,
            self.settings.MIN_ORDERBOOK_DEPTH_CONTRACTS,
        )
        risk_result = await evaluate_detected_opportunities(session, risk_config)
        execution_result = await execute_sized_opportunities(session)

        return {
            "markets_persisted": markets_persisted,
            "matches_persisted": match_result.persisted + configured_matches,
            "opportunities_persisted": opportunity_result.persisted,
            "opportunities_sized": risk_result.approved,
            "opportunities_executed": execution_result.executed,
        }

    async def _confirm_configured_matches(self, session: AsyncSession) -> int:
        confirmed = 0
        for polymarket_id, kalshi_ticker in self.settings.confirmed_match_pairs:
            poly_market = await repository.get_market_by_platform_external_id(
                session,
                Platform.POLYMARKET,
                polymarket_id,
            )
            kalshi_market = await repository.get_market_by_platform_external_id(
                session,
                Platform.KALSHI,
                kalshi_ticker,
            )
            if poly_market is None or kalshi_market is None:
                continue
            match = await repository.upsert_match(session, poly_market.id, kalshi_market.id, 1.0, None)
            await repository.confirm_match(session, match.id)
            confirmed += 1
        return confirmed

    async def _write_cycle_log(self, stats: CycleStats, state_snapshot: dict[str, object]) -> None:
        async with self.session_factory() as session:
            await repository.insert_cycle_log(
                session,
                cycle_started_at=stats.cycle_started_at,
                cycle_ended_at=stats.cycle_ended_at,
                duration_ms=stats.duration_ms,
                status=stats.status,
                paused=int(bool(state_snapshot["paused"])),
                breaker_tripped=int(bool(state_snapshot["breaker_tripped"])),
                consecutive_failures=int(state_snapshot["consecutive_failures"]),
                markets_persisted=stats.markets_persisted,
                matches_persisted=stats.matches_persisted,
                opportunities_persisted=stats.opportunities_persisted,
                opportunities_sized=stats.opportunities_sized,
                opportunities_executed=stats.opportunities_executed,
                error_message=stats.error_message,
            )
            await session.commit()
