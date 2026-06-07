"""Tests for environment-backed settings."""

from __future__ import annotations

from arb_bot.config import Settings, get_settings


def test_settings_defaults() -> None:
    """Settings expose the planned defaults."""
    settings = Settings(_env_file=None)

    assert settings.APP_ENV == "dev"
    assert settings.LOG_LEVEL == "INFO"
    assert settings.DB_PATH == "/data/arb_bot.db"
    assert settings.LIVE_TRADING is False
    assert settings.TRADE_LOOP_INTERVAL_MS == 500
    assert settings.TRADE_LOOP_MARKET_LIMIT == 100
    assert settings.TRADE_LOOP_SCOPE_MODE == "sampling"
    assert settings.CIRCUIT_BREAKER_MAX_FAILURES == 5
    assert settings.API_HOST == "0.0.0.0"
    assert settings.API_PORT == 8080
    assert settings.ENABLE_PAPER_TRADING is True
    assert settings.MIN_GROSS_SPREAD_CENTS == 6.5
    assert settings.MIN_NET_EDGE_CENTS == 2.0
    assert settings.ESTIMATED_FEE_CENTS == 0.0
    assert settings.MATCH_MIN_SIMILARITY == 0.86
    assert settings.polymarket_market_ids == []
    assert settings.kalshi_market_ids == []
    assert settings.confirmed_match_pairs == []
    assert settings.trade_loop_scope_mode == "sampling"


def test_settings_helper_properties() -> None:
    """Millisecond settings are exposed as seconds."""
    settings = Settings(_env_file=None)

    assert settings.scan_interval_sec == 1.5
    assert settings.leg_fill_timeout_sec == 2.5
    assert settings.max_market_staleness_sec == 4.0
    assert settings.trade_loop_interval_sec == 0.5


def test_settings_parses_fixed_market_ids() -> None:
    """Comma-separated fixed scope settings are exposed as clean lists."""
    settings = Settings(
        TRADE_LOOP_SCOPE_MODE="FIXED",
        POLYMARKET_MARKET_IDS="0xabc, 0xdef,,",
        KALSHI_MARKET_IDS="KXONE, KXTWO",
    )

    assert settings.trade_loop_scope_mode == "fixed"
    assert settings.polymarket_market_ids == ["0xabc", "0xdef"]
    assert settings.kalshi_market_ids == ["KXONE", "KXTWO"]


def test_settings_parses_confirmed_match_pairs() -> None:
    """Configured match pairs parse into Polymarket/Kalshi tuples."""
    settings = Settings(
        CONFIRMED_MATCH_PAIRS="0xabc=KXONE, 0xdef = KXTWO",
    )

    assert settings.confirmed_match_pairs == [("0xabc", "KXONE"), ("0xdef", "KXTWO")]


def test_get_settings_is_cached() -> None:
    """The settings factory returns a cached singleton."""
    get_settings.cache_clear()

    assert get_settings() is get_settings()
