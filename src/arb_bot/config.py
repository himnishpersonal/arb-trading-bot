"""Environment-backed runtime settings for the arbitrage bot."""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    APP_ENV: str = "dev"
    LOG_LEVEL: str = "INFO"
    DB_PATH: str = "/data/arb_bot.db"
    LIVE_TRADING: bool = False
    TRADE_LOOP_INTERVAL_MS: int = 500
    TRADE_LOOP_MARKET_LIMIT: int = 100
    TRADE_LOOP_SCOPE_MODE: str = "sampling"
    CIRCUIT_BREAKER_MAX_FAILURES: int = 5
    API_HOST: str = "0.0.0.0"
    API_PORT: int = 8080

    POLYMARKET_MARKET_IDS: str | None = None
    POLYMARKET_HOST: str | None = None
    POLYMARKET_CHAIN_ID: int | None = None
    POLYMARKET_PRIVATE_KEY: str | None = None
    POLYMARKET_FUNDER_ADDRESS: str | None = None
    POLYMARKET_API_KEY: str | None = None
    POLYMARKET_API_SECRET: str | None = None
    POLYMARKET_API_PASSPHRASE: str | None = None

    KALSHI_MARKET_IDS: str | None = None
    CONFIRMED_MATCH_PAIRS: str | None = None
    KALSHI_BASE_URL: str | None = None
    KALSHI_WS_URL: str | None = None
    KALSHI_API_KEY_ID: str | None = None
    KALSHI_PRIVATE_KEY_PATH: str | None = None
    KALSHI_PRIVATE_KEY_PEM: str | None = None
    KALSHI_PASSPHRASE: str | None = None

    MATCH_MODEL_NAME: str | None = None
    MATCH_MIN_SIMILARITY: float = 0.86

    SCAN_INTERVAL_MS: int = 1500
    MAX_MARKET_STALENESS_MS: int = 4000

    MIN_GROSS_SPREAD_CENTS: float = 6.5
    MIN_NET_EDGE_CENTS: float = 2.0
    ESTIMATED_FEE_CENTS: float = 0.0

    KELLY_FRACTION: float = 0.25
    KELLY_MAX_PROB_EDGE: float = 0.08

    MAX_POSITION_NOTIONAL_CENTS: int = 2500
    MAX_TOTAL_EXPOSURE_CENTS: int = 20000
    MAX_PLATFORM_EXPOSURE_CENTS: int = 12000
    MAX_CONCURRENT_POSITIONS: int = 8

    MAX_LEG_SLIPPAGE_CENTS: float = 1.0
    LEG_FILL_TIMEOUT_MS: int = 2500
    ORDER_RETRY_LIMIT: int = 2

    PARTIAL_FILL_HEDGE_THRESHOLD: float = 0.5
    BALANCE_BUFFER_CENTS: int = 1000
    DAILY_LOSS_LIMIT_CENTS: int = 5000
    BROKEN_HEDGE_MAX_SECONDS: int = 30
    MIN_ORDERBOOK_DEPTH_CONTRACTS: int = 25
    SETTLEMENT_RECONCILE_INTERVAL_SEC: int = 900

    ENABLE_PAPER_TRADING: bool = True

    GRAFANA_CLOUD_OTLP_ENDPOINT: str | None = None
    GRAFANA_CLOUD_OTLP_HEADERS: str | None = None
    PROMETHEUS_METRICS_PORT: int | None = None
    HEARTBEAT_INTERVAL_SEC: int | None = None

    FLY_APP_NAME: str | None = None
    FLY_REGION: str | None = None
    TZ: str | None = None

    @property
    def scan_interval_sec(self) -> float:
        """Return the scan interval expressed in seconds."""
        return self.SCAN_INTERVAL_MS / 1000.0

    @property
    def leg_fill_timeout_sec(self) -> float:
        """Return the leg fill timeout expressed in seconds."""
        return self.LEG_FILL_TIMEOUT_MS / 1000.0

    @property
    def max_market_staleness_sec(self) -> float:
        """Return the quote staleness threshold expressed in seconds."""
        return self.MAX_MARKET_STALENESS_MS / 1000.0

    @property
    def trade_loop_interval_sec(self) -> float:
        """Return the trade loop interval expressed in seconds."""
        return self.TRADE_LOOP_INTERVAL_MS / 1000.0

    @property
    def polymarket_market_ids(self) -> list[str]:
        """Return configured fixed-scope Polymarket condition IDs."""
        return _split_csv(self.POLYMARKET_MARKET_IDS)

    @property
    def kalshi_market_ids(self) -> list[str]:
        """Return configured fixed-scope Kalshi tickers."""
        return _split_csv(self.KALSHI_MARKET_IDS)

    @property
    def confirmed_match_pairs(self) -> list[tuple[str, str]]:
        """Return configured Polymarket/Kalshi confirmed match pairs."""
        pairs: list[tuple[str, str]] = []
        for item in _split_csv(self.CONFIRMED_MATCH_PAIRS):
            if "=" not in item:
                raise ValueError("CONFIRMED_MATCH_PAIRS entries must use polymarket_id=kalshi_ticker")
            polymarket_id, kalshi_ticker = item.split("=", 1)
            polymarket_id = polymarket_id.strip()
            kalshi_ticker = kalshi_ticker.strip()
            if not polymarket_id or not kalshi_ticker:
                raise ValueError("CONFIRMED_MATCH_PAIRS entries must include both market IDs")
            pairs.append((polymarket_id, kalshi_ticker))
        return pairs

    @property
    def trade_loop_scope_mode(self) -> str:
        """Return the normalized trade-loop market scope mode."""
        mode = self.TRADE_LOOP_SCOPE_MODE.strip().lower()
        if mode not in {"sampling", "fixed"}:
            raise ValueError("TRADE_LOOP_SCOPE_MODE must be 'sampling' or 'fixed'")
        return mode


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached settings instance."""
    return Settings()


def _split_csv(value: str | None) -> list[str]:
    """Split a comma-separated environment setting into non-empty values."""
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]
