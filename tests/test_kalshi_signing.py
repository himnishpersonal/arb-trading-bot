"""Tests for Kalshi RSA request signing."""

from __future__ import annotations

import base64

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from arb_bot.clients.signing import build_kalshi_auth_headers, load_private_key_from_pem, sign_kalshi_request


def _private_key() -> rsa.RSAPrivateKey:
    """Create a temporary RSA key for signing tests."""
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _private_key_pem(private_key: rsa.RSAPrivateKey) -> str:
    """Serialize a temporary RSA key to PEM text."""
    return private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")


def test_sign_kalshi_request_uses_rsa_pss_sha256_without_query_params() -> None:
    """Kalshi signatures verify against timestamp, method, and path without query parameters."""
    private_key = _private_key()
    signature = sign_kalshi_request(
        private_key,
        "1703123456789",
        "get",
        "/trade-api/v2/portfolio/orders?limit=5",
    )

    private_key.public_key().verify(
        base64.b64decode(signature),
        b"1703123456789GET/trade-api/v2/portfolio/orders",
        padding.PSS(
            mgf=padding.MGF1(hashes.SHA256()),
            salt_length=padding.PSS.DIGEST_LENGTH,
        ),
        hashes.SHA256(),
    )


def test_build_kalshi_auth_headers_contains_required_headers() -> None:
    """Authentication header construction includes Kalshi's required fields."""
    headers = build_kalshi_auth_headers(
        "key-id",
        _private_key(),
        "GET",
        "/trade-api/v2/markets",
        timestamp_ms="1703123456789",
    )

    assert set(headers) == {
        "KALSHI-ACCESS-KEY",
        "KALSHI-ACCESS-TIMESTAMP",
        "KALSHI-ACCESS-SIGNATURE",
    }
    assert headers["KALSHI-ACCESS-KEY"] == "key-id"
    assert headers["KALSHI-ACCESS-TIMESTAMP"] == "1703123456789"


def test_load_private_key_from_pem_round_trips_rsa_key() -> None:
    """PEM text settings can be loaded into an RSA private key."""
    private_key = _private_key()
    loaded = load_private_key_from_pem(_private_key_pem(private_key))

    assert isinstance(loaded, rsa.RSAPrivateKey)
