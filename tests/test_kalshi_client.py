"""Tests for the async Kalshi REST client."""

from __future__ import annotations

import base64
from collections.abc import Callable

import httpx
import orjson
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from arb_bot.clients.kalshi import KalshiClient, normalize_kalshi_market, normalize_kalshi_quote
from arb_bot.config import Settings
from arb_bot.enums import MarketStatus, Platform
from arb_bot.exceptions import AuthError, RateLimitError


def _private_key() -> rsa.RSAPrivateKey:
    """Create a temporary RSA key for client tests."""
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _settings() -> Settings:
    """Return Kalshi settings for mocked client tests."""
    return Settings(
        KALSHI_BASE_URL="https://kalshi.test/trade-api/v2",
        KALSHI_API_KEY_ID="test-key-id",
    )


def _json_response(status_code: int, payload: dict[str, object]) -> httpx.Response:
    """Build an httpx JSON response using orjson."""
    return httpx.Response(
        status_code,
        content=orjson.dumps(payload),
        headers={"content-type": "application/json"},
    )


def _client(handler: Callable[[httpx.Request], httpx.Response], private_key: rsa.RSAPrivateKey) -> KalshiClient:
    """Build a Kalshi client backed by an httpx mock transport."""
    http_client = httpx.AsyncClient(
        base_url="https://kalshi.test/trade-api/v2",
        transport=httpx.MockTransport(handler),
    )
    return KalshiClient(settings=_settings(), http_client=http_client, private_key=private_key)


def test_normalize_kalshi_market_maps_core_fields() -> None:
    """Kalshi market payloads normalize into the internal market schema."""
    normalized = normalize_kalshi_market(
        {
            "ticker": "KXTEST-YES",
            "event_ticker": "KXTEST",
            "title": "Will it rain?",
            "subtitle": "Rain in NYC",
            "rules_primary": "Primary rules",
            "rules_secondary": "Secondary rules",
            "yes_sub_title": "Rain",
            "no_sub_title": "No rain",
            "close_time": "2026-05-30T00:00:00Z",
            "status": "open",
        },
        captured_at="2026-05-22T00:00:00+00:00",
    )

    assert normalized.platform == Platform.KALSHI
    assert normalized.external_market_id == "KXTEST-YES"
    assert normalized.status == MarketStatus.OPEN
    assert normalized.rules_text == "Primary rules\n\nSecondary rules"


def test_normalize_kalshi_market_treats_active_as_open() -> None:
    """Kalshi live payloads currently use active for tradable markets."""
    normalized = normalize_kalshi_market(
        {
            "ticker": "KXTEST-ACTIVE",
            "event_ticker": "KXTEST",
            "title": "Will it rain?",
            "close_time": "2026-05-30T00:00:00Z",
            "status": "active",
        },
        captured_at="2026-05-22T00:00:00+00:00",
    )

    assert normalized.status == MarketStatus.OPEN


def test_normalize_kalshi_quote_derives_no_ask_from_yes_bid_orderbook() -> None:
    """Kalshi orderbook bids normalize into a quote snapshot."""
    quote = normalize_kalshi_quote(
        {
            "ticker": "KXTEST-YES",
            "yes_ask_dollars": "0.4200",
            "yes_ask_size_fp": "11.00",
            "last_price_dollars": "0.4100",
            "volume_24h_fp": "100.00",
            "open_interest_fp": "250.00",
        },
        {
            "orderbook_fp": {
                "yes_dollars": [["0.4000", "10.00"]],
                "no_dollars": [["0.5700", "20.00"]],
            },
        },
        captured_at="2026-05-22T00:00:00+00:00",
    )

    assert quote.yes_bid == 0.4
    assert quote.yes_ask == 0.42
    assert quote.no_bid == 0.57
    assert quote.no_ask == pytest.approx(0.6)
    assert quote.yes_bid_size == 10
    assert quote.no_bid_size == 20


async def test_kalshi_client_signs_requests_with_base_path() -> None:
    """Client requests include authenticated headers signed with the full API path."""
    private_key = _private_key()
    seen_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        return _json_response(200, {"markets": []})

    client = _client(handler, private_key)

    data = await client.get_markets(status="open", limit=50)
    await client.close()

    assert data == {"markets": []}
    request = seen_requests[0]
    timestamp = request.headers["KALSHI-ACCESS-TIMESTAMP"]
    private_key.public_key().verify(
        base64.b64decode(request.headers["KALSHI-ACCESS-SIGNATURE"]),
        f"{timestamp}GET/trade-api/v2/markets".encode("utf-8"),
        padding.PSS(
            mgf=padding.MGF1(hashes.SHA256()),
            salt_length=padding.PSS.DIGEST_LENGTH,
        ),
        hashes.SHA256(),
    )
    assert request.url.params["status"] == "open"
    assert request.url.params["limit"] == "50"


async def test_kalshi_client_maps_auth_and_rate_limit_errors() -> None:
    """Kalshi HTTP auth and rate-limit responses raise typed project exceptions."""
    private_key = _private_key()
    responses = iter([
        _json_response(401, {"error": "unauthorized"}),
        _json_response(429, {"error": "rate limited"}),
    ])

    client = _client(lambda _: next(responses), private_key)

    with pytest.raises(AuthError):
        await client.get_markets()
    with pytest.raises(RateLimitError):
        await client.get_markets()

    await client.close()


async def test_kalshi_client_fetches_normalized_market_and_quote() -> None:
    """Client read methods produce normalized market and quote schemas."""
    private_key = _private_key()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/trade-api/v2/markets" and "ticker" not in request.url.path:
            return _json_response(
                200,
                {
                    "markets": [
                        {
                            "ticker": "KXTEST-YES",
                            "event_ticker": "KXTEST",
                            "title": "Will it rain?",
                            "close_time": "2026-05-30T00:00:00Z",
                            "status": "open",
                            "yes_sub_title": "YES",
                            "no_sub_title": "NO",
                        },
                    ],
                    "cursor": "",
                },
            )
        if request.url.path == "/trade-api/v2/markets/KXTEST-YES":
            return _json_response(
                200,
                {
                    "market": {
                        "ticker": "KXTEST-YES",
                        "yes_ask_dollars": "0.4200",
                        "yes_ask_size_fp": "11.00",
                        "last_price_dollars": "0.4100",
                        "volume_24h_fp": "100.00",
                        "open_interest_fp": "250.00",
                    },
                },
            )
        if request.url.path == "/trade-api/v2/markets/KXTEST-YES/orderbook":
            return _json_response(
                200,
                {
                    "orderbook_fp": {
                        "yes_dollars": [["0.4000", "10.00"]],
                        "no_dollars": [["0.5700", "20.00"]],
                    },
                },
            )
        return _json_response(404, {"error": "not found"})

    client = _client(handler, private_key)

    markets = await client.get_normalized_markets()
    market = await client.get_normalized_market("KXTEST-YES")
    quote = await client.get_normalized_quote("KXTEST-YES")
    await client.close()

    assert markets[0].external_market_id == "KXTEST-YES"
    assert markets[0].status == MarketStatus.OPEN
    assert market.external_market_id == "KXTEST-YES"
    assert quote.external_market_id == "KXTEST-YES"
    assert quote.yes_bid == 0.4
