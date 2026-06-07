"""Tests for persisted quote arbitrage detection."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from arb_bot.db import repository
from arb_bot.db.models import MarketQuote, Opportunity
from arb_bot.detection import DetectionConfig, detect_opportunities, persist_opportunities, scan_confirmed_matches
from arb_bot.enums import Direction, MarketStatus, OpportunityStatus, Platform


def _iso(day: int, hour: int = 12, minute: int = 0) -> str:
    """Return a stable UTC ISO timestamp."""
    return datetime(2026, 5, day, hour, minute, tzinfo=UTC).isoformat()


def _config(
    min_gross_spread: float = 0.065,
    min_net_edge: float = 0.02,
    estimated_fees: float = 0.0,
    estimated_slippage: float = 0.02,
) -> DetectionConfig:
    """Build a detection config."""
    return DetectionConfig(
        min_gross_spread=min_gross_spread,
        min_net_edge=min_net_edge,
        estimated_fees=estimated_fees,
        estimated_slippage=estimated_slippage,
    )


async def _seed_confirmed_match(session: AsyncSession) -> tuple[int, int, object]:
    """Create one confirmed Polymarket/Kalshi market match."""
    poly = await repository.upsert_venue(session, Platform.POLYMARKET, "Polymarket")
    kalshi = await repository.upsert_venue(session, Platform.KALSHI, "Kalshi")
    poly_market = await repository.upsert_market(
        session,
        poly.id,
        "poly-1",
        event_id="event-1",
        title="Will it rain?",
        subtitle=None,
        rules_text=None,
        outcome_yes_label="YES",
        outcome_no_label="NO",
        category="weather",
        close_time=_iso(30),
        resolve_time=None,
        status=MarketStatus.OPEN,
        last_seen_at=_iso(22),
    )
    kalshi_market = await repository.upsert_market(
        session,
        kalshi.id,
        "kalshi-1",
        event_id="event-1",
        title="Will it rain?",
        subtitle=None,
        rules_text=None,
        outcome_yes_label="YES",
        outcome_no_label="NO",
        category="weather",
        close_time=_iso(30),
        resolve_time=None,
        status=MarketStatus.OPEN,
        last_seen_at=_iso(22),
    )
    match = await repository.upsert_match(session, poly_market.id, kalshi_market.id, 0.99, None)
    confirmed = await repository.confirm_match(session, match.id)
    return poly_market.id, kalshi_market.id, confirmed


async def _insert_quote(
    session: AsyncSession,
    market_id: int,
    *,
    captured_at: str,
    yes_ask: float | None,
    no_ask: float | None,
) -> MarketQuote:
    """Insert a minimal quote for detection."""
    return await repository.insert_quote(
        session,
        market_id,
        captured_at=captured_at,
        yes_bid=None,
        yes_ask=yes_ask,
        no_bid=None,
        no_ask=no_ask,
        yes_bid_size=None,
        yes_ask_size=None,
        no_bid_size=None,
        no_ask_size=None,
        last_trade_price=None,
        volume_24h=None,
        open_interest=None,
    )


async def test_detects_poly_yes_kalshi_no_opportunity(db_session: AsyncSession) -> None:
    """The detector finds the YES/NO direction when asks imply a spread."""
    poly_market_id, kalshi_market_id, match = await _seed_confirmed_match(db_session)
    poly_quote = await _insert_quote(db_session, poly_market_id, captured_at=_iso(22), yes_ask=0.4, no_ask=0.7)
    kalshi_quote = await _insert_quote(db_session, kalshi_market_id, captured_at=_iso(22), yes_ask=0.7, no_ask=0.5)

    candidates = detect_opportunities(match, poly_quote, kalshi_quote, _config())

    assert [candidate.direction for candidate in candidates] == [Direction.POLY_YES_KALSHI_NO]
    assert candidates[0].gross_cost == 0.9
    assert candidates[0].gross_spread == 0.09999999999999998
    assert candidates[0].net_edge == 0.07999999999999997


async def test_detects_poly_no_kalshi_yes_opportunity(db_session: AsyncSession) -> None:
    """The detector finds the NO/YES direction when asks imply a spread."""
    poly_market_id, kalshi_market_id, match = await _seed_confirmed_match(db_session)
    poly_quote = await _insert_quote(db_session, poly_market_id, captured_at=_iso(22), yes_ask=0.7, no_ask=0.39)
    kalshi_quote = await _insert_quote(db_session, kalshi_market_id, captured_at=_iso(22), yes_ask=0.5, no_ask=0.7)

    candidates = detect_opportunities(match, poly_quote, kalshi_quote, _config())

    assert [candidate.direction for candidate in candidates] == [Direction.POLY_NO_KALSHI_YES]
    assert candidates[0].gross_cost == 0.89


async def test_thresholds_filter_low_edge_opportunities(db_session: AsyncSession) -> None:
    """Candidates below gross or net thresholds are not returned."""
    poly_market_id, kalshi_market_id, match = await _seed_confirmed_match(db_session)
    poly_quote = await _insert_quote(db_session, poly_market_id, captured_at=_iso(22), yes_ask=0.48, no_ask=0.7)
    kalshi_quote = await _insert_quote(db_session, kalshi_market_id, captured_at=_iso(22), yes_ask=0.7, no_ask=0.47)

    assert detect_opportunities(match, poly_quote, kalshi_quote, _config()) == []


async def test_missing_ask_prices_are_ignored(db_session: AsyncSession) -> None:
    """Directions with missing ask prices are skipped."""
    poly_market_id, kalshi_market_id, match = await _seed_confirmed_match(db_session)
    poly_quote = await _insert_quote(db_session, poly_market_id, captured_at=_iso(22), yes_ask=None, no_ask=0.7)
    kalshi_quote = await _insert_quote(db_session, kalshi_market_id, captured_at=_iso(22), yes_ask=0.7, no_ask=0.5)

    assert detect_opportunities(match, poly_quote, kalshi_quote, _config()) == []


async def test_scan_uses_confirmed_matches_and_latest_quotes(db_session: AsyncSession) -> None:
    """Detection scans only confirmed matches and selects the newest quote per market."""
    poly_market_id, kalshi_market_id, _ = await _seed_confirmed_match(db_session)
    await _insert_quote(db_session, poly_market_id, captured_at=_iso(22, 10), yes_ask=0.8, no_ask=0.8)
    await _insert_quote(db_session, kalshi_market_id, captured_at=_iso(22, 10), yes_ask=0.8, no_ask=0.8)
    await _insert_quote(db_session, poly_market_id, captured_at=_iso(22, 11), yes_ask=0.4, no_ask=0.7)
    await _insert_quote(db_session, kalshi_market_id, captured_at=_iso(22, 11), yes_ask=0.7, no_ask=0.5)

    candidates, result = await scan_confirmed_matches(db_session, _config())

    assert result.scanned_matches == 1
    assert result.missing_quotes == 0
    assert result.candidates == 1
    assert candidates[0].poly_quote.captured_at == _iso(22, 11)
    assert candidates[0].kalshi_quote.captured_at == _iso(22, 11)


async def test_scan_counts_missing_quotes(db_session: AsyncSession) -> None:
    """Confirmed matches missing one side of quotes are counted and skipped."""
    poly_market_id, _, _ = await _seed_confirmed_match(db_session)
    await _insert_quote(db_session, poly_market_id, captured_at=_iso(22), yes_ask=0.4, no_ask=0.7)

    candidates, result = await scan_confirmed_matches(db_session, _config())

    assert candidates == []
    assert result.scanned_matches == 1
    assert result.missing_quotes == 1


async def test_persists_detected_opportunities(db_session: AsyncSession) -> None:
    """Detected candidates persist as DETECTED opportunity rows without sizing."""
    poly_market_id, kalshi_market_id, match = await _seed_confirmed_match(db_session)
    poly_quote = await _insert_quote(db_session, poly_market_id, captured_at=_iso(22), yes_ask=0.4, no_ask=0.7)
    kalshi_quote = await _insert_quote(db_session, kalshi_market_id, captured_at=_iso(22), yes_ask=0.7, no_ask=0.5)
    candidates = detect_opportunities(match, poly_quote, kalshi_quote, _config())

    result = await persist_opportunities(db_session, candidates)

    count_result = await db_session.execute(select(func.count()).select_from(Opportunity))
    rows = await repository.get_opportunity_review_rows(db_session)
    assert result.persisted == 1
    assert count_result.scalar_one() == 1
    assert rows[0]["status"] == OpportunityStatus.DETECTED
    assert rows[0]["direction"] == Direction.POLY_YES_KALSHI_NO
    assert rows[0]["net_edge"] > 0


async def test_unconfirmed_matches_are_not_scanned(db_session: AsyncSession) -> None:
    """Candidate matches are ignored until reviewed and confirmed."""
    poly_market_id, kalshi_market_id, match = await _seed_confirmed_match(db_session)
    await repository.reject_match(db_session, match.id, "not equivalent")
    await _insert_quote(db_session, poly_market_id, captured_at=_iso(22), yes_ask=0.4, no_ask=0.7)
    await _insert_quote(db_session, kalshi_market_id, captured_at=_iso(22), yes_ask=0.7, no_ask=0.5)

    candidates, result = await scan_confirmed_matches(db_session, _config())

    assert candidates == []
    assert result.scanned_matches == 0
