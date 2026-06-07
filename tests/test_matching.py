"""Tests for local market matching."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from arb_bot.db import repository
from arb_bot.db.models import MarketMatch
from arb_bot.enums import MarketStatus, MatchStatus, Platform
from arb_bot.ingestion.persist import persist_market
from arb_bot.matching import evaluate_semantic_filters, find_candidate_matches, persist_candidate_matches, score_market_pair
from arb_bot.schemas.market import NormalizedMarket


def _iso(day: int) -> str:
    """Return a stable UTC ISO timestamp."""
    return datetime(2026, 5, day, tzinfo=UTC).isoformat()


def _normalized_market(
    platform: Platform,
    external_market_id: str,
    title: str,
    *,
    category: str | None = "weather",
    rules_text: str | None = "Settles yes if rain is recorded in New York City.",
    status: MarketStatus = MarketStatus.OPEN,
    close_day: int = 30,
) -> NormalizedMarket:
    """Build a normalized market for persistence."""
    return NormalizedMarket(
        platform=platform,
        external_market_id=external_market_id,
        event_id=external_market_id,
        title=title,
        rules_text=rules_text,
        category=category,
        close_time=_iso(close_day),
        status=status,
        last_seen_at=_iso(22),
    )


async def _persist_pair(
    session: AsyncSession,
    poly_title: str,
    kalshi_title: str,
    *,
    poly_id: str = "poly-1",
    kalshi_id: str = "kalshi-1",
    category: str | None = "weather",
    rules_text: str | None = "Settles yes if rain is recorded in New York City.",
    kalshi_status: MarketStatus = MarketStatus.OPEN,
    poly_close_day: int = 30,
    kalshi_close_day: int = 30,
    kalshi_rules_text: str | None = None,
) -> tuple[object, object]:
    """Persist one Polymarket/Kalshi market pair."""
    poly = await persist_market(
        session,
        _normalized_market(
            Platform.POLYMARKET,
            poly_id,
            poly_title,
            category=category,
            rules_text=rules_text,
            close_day=poly_close_day,
        ),
    )
    kalshi = await persist_market(
        session,
        _normalized_market(
            Platform.KALSHI,
            kalshi_id,
            kalshi_title,
            category=category,
            rules_text=rules_text if kalshi_rules_text is None else kalshi_rules_text,
            status=kalshi_status,
            close_day=kalshi_close_day,
        ),
    )
    return poly, kalshi


async def test_near_identical_titles_score_above_threshold(db_session: AsyncSession) -> None:
    """Very similar markets score above the default match threshold."""
    poly, kalshi = await _persist_pair(db_session, "Will it rain in NYC?", "Will it rain in NYC?")

    score = score_market_pair(poly, kalshi)

    assert score.similarity_score >= 0.86
    assert score.title_score == 1.0


async def test_unrelated_markets_score_below_threshold(db_session: AsyncSession) -> None:
    """Unrelated markets do not pass the default match threshold."""
    poly, kalshi = await _persist_pair(
        db_session,
        "Will it rain in NYC?",
        "Will Team A win the championship?",
        category=None,
        rules_text=None,
    )

    score = score_market_pair(poly, kalshi)

    assert score.similarity_score < 0.86


async def test_matching_categories_increase_score(db_session: AsyncSession) -> None:
    """A category match contributes a small score bonus."""
    poly_same, kalshi_same = await _persist_pair(
        db_session,
        "Will it rain in NYC?",
        "Will it rain in NYC?",
        poly_id="poly-same",
        kalshi_id="kalshi-same",
        category="weather",
        rules_text=None,
    )
    poly_diff, kalshi_diff = await _persist_pair(
        db_session,
        "Will it snow in NYC?",
        "Will it snow in NYC?",
        poly_id="poly-diff",
        kalshi_id="kalshi-diff",
        category=None,
        rules_text=None,
    )

    assert score_market_pair(poly_same, kalshi_same).similarity_score > score_market_pair(poly_diff, kalshi_diff).similarity_score


async def test_rules_overlap_is_computed_when_both_sides_have_rules(db_session: AsyncSession) -> None:
    """Rule overlap is available when both markets include rules text."""
    poly, kalshi = await _persist_pair(
        db_session,
        "Will it rain in NYC?",
        "Will it rain in NYC?",
        rules_text="Rain is recorded in New York City.",
    )

    score = score_market_pair(poly, kalshi)

    assert score.rule_overlap_score == 1.0


async def test_open_polymarket_and_kalshi_markets_persist_candidate_matches(db_session: AsyncSession) -> None:
    """Matching run persists open cross-venue candidates."""
    await _persist_pair(db_session, "Will it rain in NYC?", "Will it rain in NYC?")

    candidates = await find_candidate_matches(db_session)
    result = await persist_candidate_matches(db_session, candidates)

    assert result.persisted == 1
    rows = await repository.get_match_review_rows(db_session)
    assert rows[0]["match_status"] == MatchStatus.CANDIDATE
    assert rows[0]["polymarket_title"] == "Will it rain in NYC?"


async def test_high_confidence_candidates_can_be_auto_confirmed(db_session: AsyncSession) -> None:
    """Offline matching can auto-confirm only high-confidence semantic matches."""
    await _persist_pair(db_session, "Will it rain in NYC?", "Will it rain in NYC?")

    candidates = await find_candidate_matches(db_session)
    result = await persist_candidate_matches(db_session, candidates, auto_confirm_min_similarity=0.98)

    assert result.persisted == 1
    assert result.auto_confirmed == 1
    rows = await repository.get_match_review_rows(db_session, MatchStatus.CONFIRMED)
    assert rows[0]["match_status"] == MatchStatus.CONFIRMED


async def test_closed_markets_are_ignored(db_session: AsyncSession) -> None:
    """Non-open markets are not included in candidate generation."""
    await _persist_pair(
        db_session,
        "Will it rain in NYC?",
        "Will it rain in NYC?",
        kalshi_status=MarketStatus.CLOSED,
    )

    assert await find_candidate_matches(db_session) == []


async def test_repeated_generation_updates_instead_of_duplicates(db_session: AsyncSession) -> None:
    """Candidate persistence uses the existing unique pair instead of duplicating."""
    await _persist_pair(db_session, "Will it rain in NYC?", "Will it rain in NYC?")

    first = await find_candidate_matches(db_session)
    await persist_candidate_matches(db_session, first)
    second = await find_candidate_matches(db_session)
    await persist_candidate_matches(db_session, second)

    count_result = await db_session.execute(select(func.count()).select_from(MarketMatch))
    assert count_result.scalar_one() == 1


async def test_rejected_pairs_are_not_recreated_by_generation(db_session: AsyncSession) -> None:
    """Rejected match pairs are excluded from later generation."""
    poly, kalshi = await _persist_pair(db_session, "Will it rain in NYC?", "Will it rain in NYC?")
    match = await repository.upsert_match(db_session, poly.id, kalshi.id, 0.95, 1.0)
    await repository.reject_match(db_session, match.id, "not equivalent")

    candidates = await find_candidate_matches(db_session)
    await persist_candidate_matches(db_session, candidates)

    rows = await repository.get_match_review_rows(db_session, MatchStatus.REJECTED)
    count_result = await db_session.execute(select(func.count()).select_from(MarketMatch))
    assert candidates == []
    assert len(rows) == 1
    assert count_result.scalar_one() == 1


async def test_semantic_filters_pass_same_event_date_and_team(db_session: AsyncSession) -> None:
    """Equivalent event/date/team descriptions pass hard semantic filters."""
    poly, kalshi = await _persist_pair(
        db_session,
        "Will Team A win on May 30?",
        "Will Team A win on May 30?",
        category="sports",
        rules_text="Settles yes if Team A wins.",
    )

    result = evaluate_semantic_filters(poly, kalshi)

    assert result.passed is True
    assert result.rejection_reasons == ()


async def test_semantic_filters_reject_different_team_date_and_threshold(db_session: AsyncSession) -> None:
    """Hard filters reject pairs with mismatched date, team, and numeric threshold."""
    poly, kalshi = await _persist_pair(
        db_session,
        "Will Team A score over 48.5 points?",
        "Will Team B score over 50.5 points?",
        category="sports",
        rules_text="Settles yes if Team A scores over 48.5 points.",
        kalshi_rules_text="Settles yes if Team B scores over 50.5 points.",
        poly_close_day=30,
        kalshi_close_day=31,
    )

    result = evaluate_semantic_filters(poly, kalshi)

    assert result.passed is False
    assert set(result.rejection_reasons) >= {
        "date_mismatch",
        "numeric_threshold_mismatch",
        "entity_mismatch",
    }


async def test_semantic_filters_reject_different_settlement_wording(db_session: AsyncSession) -> None:
    """Similar titles with opposite settlement criteria are not auto-confirmed."""
    poly, kalshi = await _persist_pair(
        db_session,
        "Will Team A win?",
        "Will Team A win?",
        category="sports",
        rules_text="Settles yes if Team A wins.",
        kalshi_rules_text="Settles yes if Team A loses.",
    )

    result = evaluate_semantic_filters(poly, kalshi)

    assert result.passed is False
    assert "settlement_mismatch" in result.rejection_reasons
