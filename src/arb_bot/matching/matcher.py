"""Deterministic local market matching."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from math import sqrt
import re

from sqlalchemy.ext.asyncio import AsyncSession

from arb_bot.db import repository
from arb_bot.db.models import Market, MarketMatch
from arb_bot.enums import Platform


_TOKEN_RE = re.compile(r"[a-z0-9]+")
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
_STOPWORDS = {
    "a",
    "an",
    "and",
    "at",
    "be",
    "by",
    "for",
    "if",
    "in",
    "is",
    "it",
    "of",
    "on",
    "or",
    "the",
    "to",
    "will",
    "yes",
    "no",
}
_SETTLEMENT_KEYWORDS = {
    "beat",
    "close",
    "finish",
    "record",
    "recorded",
    "settle",
    "settles",
    "score",
    "scores",
    "win",
    "wins",
}
_OUTCOME_KEYWORDS = {
    "beat",
    "beats",
    "lose",
    "loses",
    "loss",
    "rain",
    "snow",
    "score",
    "scores",
    "win",
    "wins",
}


@dataclass(frozen=True)
class MatchScore:
    """Similarity scores for a candidate market pair."""

    similarity_score: float
    title_score: float
    semantic_score: float
    rule_overlap_score: float | None
    category_score: float


@dataclass(frozen=True)
class MatchCandidate:
    """A scored Polymarket/Kalshi market pair."""

    polymarket_market: Market
    kalshi_market: Market
    score: MatchScore
    semantic_filter: "SemanticFilterResult" = field(default_factory=lambda: SemanticFilterResult(True, ()))


@dataclass(frozen=True)
class MatchRunResult:
    """Persistence summary for a matching run."""

    candidates: int
    persisted: int
    auto_confirmed: int = 0
    rejected: int = 0
    rejection_counts: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class SemanticFilterResult:
    """Hard-filter decision and audit reasons for a market pair."""

    passed: bool
    rejection_reasons: tuple[str, ...]


def score_market_pair(poly_market: Market, kalshi_market: Market) -> MatchScore:
    """Score whether two persisted markets describe the same event."""
    title_score = _sequence_similarity(poly_market.title, kalshi_market.title)
    semantic_score = _semantic_similarity(poly_market.title, kalshi_market.title)
    rule_overlap_score = _rule_overlap(poly_market.rules_text, kalshi_market.rules_text)
    category_score = _category_match(poly_market.category, kalshi_market.category)

    if rule_overlap_score is None:
        similarity = (title_score * 0.7) + (semantic_score * 0.2) + (category_score * 0.1)
    else:
        similarity = (
            (title_score * 0.6)
            + (semantic_score * 0.2)
            + (rule_overlap_score * 0.1)
            + (category_score * 0.1)
        )

    return MatchScore(
        similarity_score=_clamp(similarity),
        title_score=_clamp(title_score),
        semantic_score=_clamp(semantic_score),
        rule_overlap_score=None if rule_overlap_score is None else _clamp(rule_overlap_score),
        category_score=category_score,
    )


def evaluate_semantic_filters(poly_market: Market, kalshi_market: Market) -> SemanticFilterResult:
    """Apply deterministic equivalence filters before auto-confirming a market pair."""
    reasons: list[str] = []
    if not _same_close_date(poly_market.close_time, kalshi_market.close_time):
        reasons.append("date_mismatch")

    if _numeric_values(poly_market) != _numeric_values(kalshi_market):
        reasons.append("numeric_threshold_mismatch")

    if not _entity_overlap(poly_market, kalshi_market):
        reasons.append("entity_mismatch")

    if not _settlement_overlap(poly_market, kalshi_market):
        reasons.append("settlement_mismatch")

    return SemanticFilterResult(passed=not reasons, rejection_reasons=tuple(reasons))


async def find_candidate_matches(
    session: AsyncSession,
    min_similarity: float = 0.86,
    limit: int | None = None,
    apply_semantic_filters: bool = True,
) -> list[MatchCandidate]:
    """Find scored open market pairs above the similarity threshold."""
    poly_markets = await repository.get_open_markets_by_platform(session, Platform.POLYMARKET)
    kalshi_markets = await repository.get_open_markets_by_platform(session, Platform.KALSHI)
    rejected_pairs = await repository.get_rejected_match_pairs(session)
    candidates: list[MatchCandidate] = []

    for poly_market in poly_markets:
        for kalshi_market in kalshi_markets:
            pair = (poly_market.id, kalshi_market.id)
            if pair in rejected_pairs:
                continue
            semantic_filter = evaluate_semantic_filters(poly_market, kalshi_market)
            if apply_semantic_filters and not semantic_filter.passed:
                continue
            score = score_market_pair(poly_market, kalshi_market)
            if score.similarity_score >= min_similarity:
                candidates.append(MatchCandidate(poly_market, kalshi_market, score, semantic_filter))

    candidates.sort(key=lambda candidate: candidate.score.similarity_score, reverse=True)
    return candidates[:limit] if limit is not None else candidates


async def persist_candidate_matches(
    session: AsyncSession,
    candidates: list[MatchCandidate],
    auto_confirm_min_similarity: float | None = None,
) -> MatchRunResult:
    """Persist scored candidates as market_matches rows."""
    persisted = 0
    auto_confirmed = 0
    rejection_counts: Counter[str] = Counter()
    for candidate in candidates:
        if not candidate.semantic_filter.passed:
            rejection_counts.update(candidate.semantic_filter.rejection_reasons)
            continue
        market_match = await repository.upsert_match(
            session,
            candidate.polymarket_market.id,
            candidate.kalshi_market.id,
            candidate.score.similarity_score,
            candidate.score.rule_overlap_score,
        )
        persisted += 1
        if (
            auto_confirm_min_similarity is not None
            and candidate.semantic_filter.passed
            and candidate.score.similarity_score >= auto_confirm_min_similarity
        ):
            await repository.confirm_match(session, market_match.id)
            auto_confirmed += 1
    await session.commit()
    return MatchRunResult(
        candidates=len(candidates),
        persisted=persisted,
        auto_confirmed=auto_confirmed,
        rejected=sum(rejection_counts.values()),
        rejection_counts=dict(rejection_counts),
    )


def _sequence_similarity(left: str | None, right: str | None) -> float:
    left_normalized = _normalize_text(left)
    right_normalized = _normalize_text(right)
    if not left_normalized or not right_normalized:
        return 0.0
    return SequenceMatcher(None, left_normalized, right_normalized).ratio()


def _rule_overlap(left: str | None, right: str | None) -> float | None:
    left_tokens = set(_tokens(left))
    right_tokens = set(_tokens(right))
    if not left_tokens or not right_tokens:
        return None
    return len(left_tokens & right_tokens) / len(left_tokens | right_tokens)


def _category_match(left: str | None, right: str | None) -> float:
    left_normalized = _normalize_text(left)
    right_normalized = _normalize_text(right)
    if not left_normalized or not right_normalized:
        return 0.0
    return 1.0 if left_normalized == right_normalized else 0.0


def _semantic_similarity(left: str | None, right: str | None) -> float:
    """Dependency-free local embedding equivalent based on token-count cosine."""
    left_counts = Counter(_content_tokens(left))
    right_counts = Counter(_content_tokens(right))
    if not left_counts or not right_counts:
        return 0.0
    dot_product = sum(count * right_counts[token] for token, count in left_counts.items())
    left_norm = sqrt(sum(count * count for count in left_counts.values()))
    right_norm = sqrt(sum(count * count for count in right_counts.values()))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return dot_product / (left_norm * right_norm)


def _same_close_date(left: str | None, right: str | None) -> bool:
    if not left or not right:
        return True
    return left[:10] == right[:10]


def _numeric_values(market: Market) -> tuple[str, ...]:
    text = " ".join(part for part in (market.title, market.subtitle, market.rules_text) if part)
    return tuple(_NUMBER_RE.findall(text))


def _entity_overlap(poly_market: Market, kalshi_market: Market) -> bool:
    left = set(_entity_terms(poly_market.title))
    right = set(_entity_terms(kalshi_market.title))
    if not left or not right:
        return True
    left_teams = {term for term in left if term.startswith("team_")}
    right_teams = {term for term in right if term.startswith("team_")}
    if left_teams and right_teams and left_teams.isdisjoint(right_teams):
        return False
    return bool(left & right)


def _settlement_overlap(poly_market: Market, kalshi_market: Market) -> bool:
    if poly_market.rules_text and kalshi_market.rules_text:
        left_text = poly_market.rules_text
        right_text = kalshi_market.rules_text
    else:
        left_text = " ".join(part for part in (poly_market.title, poly_market.rules_text) if part)
        right_text = " ".join(part for part in (kalshi_market.title, kalshi_market.rules_text) if part)
    left_outcomes = set(_tokens(left_text)) & _OUTCOME_KEYWORDS
    right_outcomes = set(_tokens(right_text)) & _OUTCOME_KEYWORDS
    if left_outcomes and right_outcomes:
        return bool(left_outcomes & right_outcomes)

    left_settlement = set(_tokens(left_text)) & _SETTLEMENT_KEYWORDS
    right_settlement = set(_tokens(right_text)) & _SETTLEMENT_KEYWORDS
    if not left_settlement or not right_settlement:
        return True
    return bool(left_settlement & right_settlement)


def _normalize_text(value: str | None) -> str:
    if value is None:
        return ""
    return " ".join(_tokens(value))


def _tokens(value: str | None) -> list[str]:
    if value is None:
        return []
    return _TOKEN_RE.findall(value.lower())


def _content_tokens(value: str | None) -> list[str]:
    return [token for token in _tokens(value) if token not in _STOPWORDS]


def _entity_terms(value: str | None) -> list[str]:
    tokens = _tokens(value)
    terms = [token for token in tokens if token not in _STOPWORDS]
    for index, token in enumerate(tokens[:-1]):
        if token == "team":
            terms.append(f"team_{tokens[index + 1]}")
    return terms


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))
