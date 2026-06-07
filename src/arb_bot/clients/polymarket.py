"""Read-only Polymarket CLOB client wrapper."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from arb_bot.config import Settings, get_settings
from arb_bot.enums import MarketStatus, Platform
from arb_bot.exceptions import ApiError, ConfigError
from arb_bot.schemas.market import NormalizedMarket, NormalizedQuote


DEFAULT_POLYMARKET_HOST = "https://clob.polymarket.com"


def _utc_now_iso() -> str:
    """Return the current UTC timestamp as an ISO-8601 string."""
    return datetime.now(UTC).isoformat()


def _get_value(source: Any, key: str, default: Any = None) -> Any:
    """Read a value from a mapping or SDK object."""
    if isinstance(source, dict):
        return source.get(key, default)
    return getattr(source, key, default)


def _to_float(value: object) -> float | None:
    """Convert SDK price and size values to floats."""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value: object) -> int | None:
    """Convert SDK size values to integer contracts."""
    converted = _to_float(value)
    return int(converted) if converted is not None else None


def _status_from_polymarket(raw_market: dict[str, Any]) -> MarketStatus:
    """Map Polymarket market flags to internal market status."""
    if raw_market.get("closed") is True:
        return MarketStatus.CLOSED
    if raw_market.get("active") is False or raw_market.get("archived") is True:
        return MarketStatus.INACTIVE
    if raw_market.get("accepting_orders") is False:
        return MarketStatus.INACTIVE
    return MarketStatus.OPEN


def _extract_markets(payload: Any) -> list[dict[str, Any]]:
    """Extract a market list from common py-clob-client response shapes."""
    if isinstance(payload, dict):
        data = payload.get("data", payload.get("markets", []))
        return list(data) if isinstance(data, list) else []
    return list(payload) if isinstance(payload, list) else []


def _extract_tokens(raw_market: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract token metadata from common Polymarket market payload shapes."""
    tokens = raw_market.get("tokens") or raw_market.get("clobTokenIds") or []
    if isinstance(tokens, list) and tokens and isinstance(tokens[0], dict):
        return tokens
    if isinstance(tokens, list):
        outcomes = raw_market.get("outcomes") or ["YES", "NO"]
        return [
            {"token_id": str(token_id), "outcome": str(outcomes[index]) if index < len(outcomes) else str(index)}
            for index, token_id in enumerate(tokens)
        ]
    return []


def _token_id_for_outcome(raw_market: dict[str, Any], outcome_name: str) -> str | None:
    """Return the token ID for a named outcome in a binary Polymarket market."""
    for token in _extract_tokens(raw_market):
        outcome = str(token.get("outcome") or token.get("name") or "").lower()
        if outcome == outcome_name.lower():
            token_id = token.get("token_id") or token.get("tokenId") or token.get("asset_id") or token.get("id")
            return str(token_id) if token_id is not None else None
    return None


def _token_id_at_index(raw_market: dict[str, Any], index: int) -> str | None:
    """Return a token ID by binary outcome slot."""
    tokens = _extract_tokens(raw_market)
    if index >= len(tokens):
        return None
    token = tokens[index]
    token_id = token.get("token_id") or token.get("tokenId") or token.get("asset_id") or token.get("id")
    return str(token_id) if token_id is not None else None


def _outcome_label_at_index(raw_market: dict[str, Any], index: int, default: str) -> str:
    """Return an outcome label by binary outcome slot."""
    tokens = _extract_tokens(raw_market)
    if index >= len(tokens):
        return default
    label = tokens[index].get("outcome") or tokens[index].get("name")
    return str(label) if label else default


def _best_bid(book: Any) -> tuple[float | None, int | None]:
    """Return the best bid price and size from an order book."""
    bids = _get_value(book, "bids", []) or []
    if not bids:
        return None, None
    best = max(bids, key=lambda level: _to_float(_get_value(level, "price")) or -1.0)
    return _to_float(_get_value(best, "price")), _to_int(_get_value(best, "size"))


def _best_ask(book: Any) -> tuple[float | None, int | None]:
    """Return the best ask price and size from an order book."""
    asks = _get_value(book, "asks", []) or []
    if not asks:
        return None, None
    best = min(asks, key=lambda level: _to_float(_get_value(level, "price")) or 2.0)
    return _to_float(_get_value(best, "price")), _to_int(_get_value(best, "size"))


class PolymarketClient:
    """Read-only wrapper around the official py-clob-client SDK."""

    def __init__(
        self,
        settings: Settings | None = None,
        sdk_client: Any | None = None,
        sdk_factory: Callable[[str], Any] | None = None,
    ) -> None:
        """Initialize the wrapper with settings and optional injected SDK client."""
        self.settings = settings or get_settings()
        self.host = self.settings.POLYMARKET_HOST or DEFAULT_POLYMARKET_HOST
        self._sdk_client = sdk_client
        self._sdk_factory = sdk_factory

    @property
    def sdk_client(self) -> Any:
        """Return the underlying py-clob-client instance."""
        if self._sdk_client is None:
            factory = self._sdk_factory or _default_sdk_factory
            self._sdk_client = factory(self.host)
        return self._sdk_client

    def get_markets(self, next_cursor: str | None = None) -> dict[str, Any]:
        """Fetch a page of Polymarket CLOB markets."""
        try:
            market_fetcher = getattr(self.sdk_client, "get_sampling_markets", self.sdk_client.get_markets)
            if next_cursor is None:
                return market_fetcher()
            return market_fetcher(next_cursor=next_cursor)
        except Exception as exc:  # noqa: BLE001 - SDK raises broad exception types.
            raise ApiError(
                "Polymarket market request failed",
                venue=Platform.POLYMARKET.value,
                context={"next_cursor": next_cursor, "error": str(exc)},
            ) from exc

    def get_market(self, condition_id: str) -> dict[str, Any]:
        """Fetch a single Polymarket CLOB market by condition ID."""
        try:
            payload = self.sdk_client.get_market(condition_id)
        except Exception as exc:  # noqa: BLE001 - SDK raises broad exception types.
            raise ApiError(
                "Polymarket market request failed",
                venue=Platform.POLYMARKET.value,
                context={"condition_id": condition_id, "error": str(exc)},
            ) from exc
        if isinstance(payload, dict) and isinstance(payload.get("market"), dict):
            return payload["market"]
        return payload

    def get_order_book(self, token_id: str) -> Any:
        """Fetch a Polymarket token order book."""
        try:
            return self.sdk_client.get_order_book(token_id)
        except Exception as exc:  # noqa: BLE001 - SDK raises broad exception types.
            raise ApiError(
                "Polymarket order book request failed",
                venue=Platform.POLYMARKET.value,
                context={"token_id": token_id, "error": str(exc)},
            ) from exc

    def get_normalized_markets(self, next_cursor: str | None = None) -> list[NormalizedMarket]:
        """Fetch and normalize a page of Polymarket markets."""
        payload = self.get_markets(next_cursor=next_cursor)
        return [normalize_polymarket_market(market) for market in _extract_markets(payload)]

    def get_normalized_market(self, condition_id: str) -> NormalizedMarket:
        """Fetch and normalize one Polymarket market by condition ID."""
        return normalize_polymarket_market(self.get_market(condition_id))

    def get_normalized_quote(self, raw_market: dict[str, Any]) -> NormalizedQuote:
        """Fetch token books for a market and normalize the top-of-book quote."""
        yes_token_id = _token_id_for_outcome(raw_market, "YES") or _token_id_at_index(raw_market, 0)
        no_token_id = _token_id_for_outcome(raw_market, "NO") or _token_id_at_index(raw_market, 1)
        if yes_token_id is None or no_token_id is None:
            raise ConfigError(
                "Polymarket binary market is missing two token IDs",
                {"market": raw_market.get("condition_id") or raw_market.get("conditionId")},
            )
        return normalize_polymarket_quote(
            raw_market,
            yes_book=self.get_order_book(yes_token_id),
            no_book=self.get_order_book(no_token_id),
        )


def _default_sdk_factory(host: str) -> Any:
    """Create the official py-clob-client in read-only mode."""
    try:
        from py_clob_client.client import ClobClient
    except ImportError as exc:
        raise ConfigError("py-clob-client is required for Polymarket support") from exc
    return ClobClient(host)


def normalize_polymarket_market(raw_market: dict[str, Any], captured_at: str | None = None) -> NormalizedMarket:
    """Normalize a Polymarket market payload into the internal market schema."""
    title = raw_market.get("question") or raw_market.get("title") or raw_market.get("market_slug")
    external_market_id = raw_market.get("condition_id") or raw_market.get("conditionId") or raw_market.get("id")
    return NormalizedMarket(
        platform=Platform.POLYMARKET,
        external_market_id=str(external_market_id),
        event_id=raw_market.get("market_slug") or raw_market.get("slug"),
        title=str(title),
        subtitle=raw_market.get("description"),
        rules_text=raw_market.get("description"),
        outcome_yes_label=_outcome_label_at_index(raw_market, 0, "YES"),
        outcome_no_label=_outcome_label_at_index(raw_market, 1, "NO"),
        category=raw_market.get("category"),
        close_time=str(raw_market.get("end_date_iso") or raw_market.get("endDate") or raw_market.get("end_date") or ""),
        resolve_time=raw_market.get("resolution_time") or raw_market.get("resolved_at"),
        status=_status_from_polymarket(raw_market),
        last_seen_at=captured_at or _utc_now_iso(),
        raw=raw_market,
    )


def normalize_polymarket_quote(
    raw_market: dict[str, Any],
    yes_book: Any,
    no_book: Any,
    captured_at: str | None = None,
) -> NormalizedQuote:
    """Normalize YES and NO token order books into a quote snapshot."""
    yes_bid, yes_bid_size = _best_bid(yes_book)
    yes_ask, yes_ask_size = _best_ask(yes_book)
    no_bid, no_bid_size = _best_bid(no_book)
    no_ask, no_ask_size = _best_ask(no_book)
    external_market_id = raw_market.get("condition_id") or raw_market.get("conditionId") or raw_market.get("id")
    return NormalizedQuote(
        platform=Platform.POLYMARKET,
        external_market_id=str(external_market_id),
        captured_at=captured_at or _utc_now_iso(),
        yes_bid=yes_bid,
        yes_ask=yes_ask,
        no_bid=no_bid,
        no_ask=no_ask,
        yes_bid_size=yes_bid_size,
        yes_ask_size=yes_ask_size,
        no_bid_size=no_bid_size,
        no_ask_size=no_ask_size,
        last_trade_price=_to_float(raw_market.get("last_trade_price") or raw_market.get("lastTradePrice")),
        volume_24h=_to_float(raw_market.get("volume_24hr") or raw_market.get("volume24hr")),
        open_interest=_to_float(raw_market.get("open_interest") or raw_market.get("openInterest")),
        raw={"market": raw_market, "yes_book": yes_book, "no_book": no_book},
    )
