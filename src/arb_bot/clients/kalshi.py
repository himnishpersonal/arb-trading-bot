"""Async read-only Kalshi REST client."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx
import orjson
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from arb_bot.clients.signing import build_kalshi_auth_headers, load_kalshi_private_key
from arb_bot.config import Settings, get_settings
from arb_bot.enums import MarketStatus, Platform
from arb_bot.exceptions import ApiError, AuthError, ConfigError, RateLimitError
from arb_bot.schemas.market import NormalizedMarket, NormalizedQuote


DEFAULT_KALSHI_BASE_URL = "https://external-api.kalshi.com/trade-api/v2"


def _utc_now_iso() -> str:
    """Return the current UTC timestamp as an ISO-8601 string."""
    return datetime.now(UTC).isoformat()


def _to_float(value: object) -> float | None:
    """Convert Kalshi fixed-point string values to floats."""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value: object) -> int | None:
    """Convert Kalshi fixed-point size values to integer contracts."""
    converted = _to_float(value)
    return int(converted) if converted is not None else None


def _status_from_kalshi(status: str | None) -> MarketStatus:
    """Map Kalshi market status values to internal market statuses."""
    if status in {"open", "active"}:
        return MarketStatus.OPEN
    if status in {"closed", "finalized"}:
        return MarketStatus.CLOSED
    if status == "settled":
        return MarketStatus.SETTLED
    return MarketStatus.INACTIVE


class KalshiClient:
    """Authenticated async client for Kalshi read-only market data."""

    def __init__(
        self,
        settings: Settings | None = None,
        http_client: httpx.AsyncClient | None = None,
        private_key: RSAPrivateKey | None = None,
    ) -> None:
        """Initialize the client from settings and optional test doubles."""
        self.settings = settings or get_settings()
        self.base_url = (self.settings.KALSHI_BASE_URL or DEFAULT_KALSHI_BASE_URL).rstrip("/")
        self._base_path = urlsplit(self.base_url).path.rstrip("/")
        self.api_key_id = self.settings.KALSHI_API_KEY_ID
        self.private_key = private_key
        self._owns_http_client = http_client is None
        self.http_client = http_client or httpx.AsyncClient(base_url=self.base_url, timeout=10.0)

    async def close(self) -> None:
        """Close the underlying HTTP client when this object created it."""
        if self._owns_http_client:
            await self.http_client.aclose()

    async def __aenter__(self) -> "KalshiClient":
        """Enter the async context manager."""
        return self

    async def __aexit__(self, *_: object) -> None:
        """Exit the async context manager and close owned resources."""
        await self.close()

    def _auth_headers(self, method: str, path: str) -> dict[str, str]:
        """Return Kalshi authentication headers for a request."""
        if not self.api_key_id:
            raise ConfigError("KALSHI_API_KEY_ID is required for Kalshi requests")
        if self.private_key is None:
            self.private_key = load_kalshi_private_key(self.settings)
        signing_path = f"{self._base_path}{path}" if self._base_path else path
        return build_kalshi_auth_headers(self.api_key_id, self.private_key, method, signing_path)

    @retry(
        retry=retry_if_exception_type(httpx.TransportError),
        wait=wait_exponential(multiplier=0.1, min=0.1, max=1.0),
        stop=stop_after_attempt(3),
        reraise=True,
    )
    async def _request(
        self,
        method: str,
        path: str,
        params: dict[str, object] | None = None,
    ) -> dict[str, Any]:
        """Send an authenticated request and return decoded JSON."""
        headers = self._auth_headers(method, path)
        response = await self.http_client.request(method, path, params=params, headers=headers)
        if response.status_code == 429:
            raise RateLimitError("Kalshi rate limit exceeded", venue=Platform.KALSHI.value, status_code=429)
        if response.status_code in {401, 403}:
            raise AuthError("Kalshi authentication failed", venue=Platform.KALSHI.value, status_code=response.status_code)
        if response.status_code >= 400:
            raise ApiError(
                "Kalshi API request failed",
                venue=Platform.KALSHI.value,
                status_code=response.status_code,
                context={"path": path, "body": response.text},
            )
        return orjson.loads(response.content)

    async def get_markets(
        self,
        status: str | None = "open",
        limit: int = 100,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """Fetch a single page of Kalshi markets."""
        params: dict[str, object] = {"limit": limit}
        if status is not None:
            params["status"] = status
        if cursor:
            params["cursor"] = cursor
        return await self._request("GET", "/markets", params=params)

    async def get_market(self, ticker: str) -> dict[str, Any]:
        """Fetch a single Kalshi market by ticker."""
        return await self._request("GET", f"/markets/{ticker}")

    async def get_orderbook(self, ticker: str, depth: int = 1) -> dict[str, Any]:
        """Fetch a Kalshi market orderbook."""
        return await self._request("GET", f"/markets/{ticker}/orderbook", params={"depth": depth})

    async def get_normalized_markets(self, status: str | None = "open", limit: int = 100) -> list[NormalizedMarket]:
        """Fetch and normalize one page of Kalshi markets."""
        data = await self.get_markets(status=status, limit=limit)
        return [normalize_kalshi_market(market) for market in data.get("markets", [])]

    async def get_normalized_market(self, ticker: str) -> NormalizedMarket:
        """Fetch and normalize one Kalshi market by ticker."""
        data = await self.get_market(ticker)
        return normalize_kalshi_market(data.get("market", {}))

    async def get_normalized_quote(self, ticker: str) -> NormalizedQuote:
        """Fetch and normalize a Kalshi top-of-book quote."""
        market_data = await self.get_market(ticker)
        market = market_data.get("market", {})
        orderbook_data = await self.get_orderbook(ticker, depth=1)
        return normalize_kalshi_quote(market, orderbook_data)


def normalize_kalshi_market(raw_market: dict[str, Any], captured_at: str | None = None) -> NormalizedMarket:
    """Normalize a Kalshi market payload into the internal market schema."""
    last_seen_at = captured_at or _utc_now_iso()
    rules = "\n\n".join(
        str(value)
        for value in (raw_market.get("rules_primary"), raw_market.get("rules_secondary"))
        if value
    ) or None
    return NormalizedMarket(
        platform=Platform.KALSHI,
        external_market_id=str(raw_market["ticker"]),
        event_id=raw_market.get("event_ticker"),
        title=str(raw_market.get("title") or raw_market.get("subtitle") or raw_market["ticker"]),
        subtitle=raw_market.get("subtitle"),
        rules_text=rules,
        outcome_yes_label=str(raw_market.get("yes_sub_title") or "YES"),
        outcome_no_label=str(raw_market.get("no_sub_title") or "NO"),
        category=raw_market.get("series_ticker"),
        close_time=str(raw_market.get("close_time") or raw_market.get("expiration_time") or ""),
        resolve_time=raw_market.get("expected_expiration_time") or raw_market.get("settlement_ts"),
        status=_status_from_kalshi(raw_market.get("status")),
        last_seen_at=last_seen_at,
        raw=raw_market,
    )


def normalize_kalshi_quote(
    raw_market: dict[str, Any],
    raw_orderbook: dict[str, Any],
    captured_at: str | None = None,
) -> NormalizedQuote:
    """Normalize Kalshi market and orderbook payloads into a quote snapshot."""
    orderbook = raw_orderbook.get("orderbook_fp", {})
    yes_levels = orderbook.get("yes_dollars") or []
    no_levels = orderbook.get("no_dollars") or []
    yes_best = yes_levels[0] if yes_levels else [raw_market.get("yes_bid_dollars"), raw_market.get("yes_bid_size_fp")]
    no_best = no_levels[0] if no_levels else [raw_market.get("no_bid_dollars"), None]
    yes_bid = _to_float(yes_best[0] if yes_best else raw_market.get("yes_bid_dollars"))
    no_bid = _to_float(no_best[0] if no_best else raw_market.get("no_bid_dollars"))
    yes_bid_size = _to_int(yes_best[1] if len(yes_best) > 1 else raw_market.get("yes_bid_size_fp"))
    no_bid_size = _to_int(no_best[1] if len(no_best) > 1 else None)

    return NormalizedQuote(
        platform=Platform.KALSHI,
        external_market_id=str(raw_market["ticker"]),
        captured_at=captured_at or _utc_now_iso(),
        yes_bid=yes_bid,
        yes_ask=_to_float(raw_market.get("yes_ask_dollars")),
        no_bid=no_bid,
        no_ask=(1.0 - yes_bid) if yes_bid is not None else _to_float(raw_market.get("no_ask_dollars")),
        yes_bid_size=yes_bid_size,
        yes_ask_size=_to_int(raw_market.get("yes_ask_size_fp")),
        no_bid_size=no_bid_size,
        no_ask_size=yes_bid_size,
        last_trade_price=_to_float(raw_market.get("last_price_dollars")),
        volume_24h=_to_float(raw_market.get("volume_24h_fp")),
        open_interest=_to_float(raw_market.get("open_interest_fp")),
        raw={"market": raw_market, "orderbook": raw_orderbook},
    )
