"""Kalshi RSA-PSS request signing helpers."""

from __future__ import annotations

import base64
from pathlib import Path
import time
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from arb_bot.config import Settings
from arb_bot.exceptions import ConfigError


RSAPrivateKey = rsa.RSAPrivateKey


def current_timestamp_ms() -> str:
    """Return the current Unix timestamp in milliseconds as a string."""
    return str(int(time.time() * 1000))


def load_private_key_from_pem(
    private_key_pem: str,
    passphrase: str | None = None,
) -> RSAPrivateKey:
    """Load an RSA private key from a PEM string."""
    password = passphrase.encode("utf-8") if passphrase else None
    key = serialization.load_pem_private_key(
        private_key_pem.encode("utf-8"),
        password=password,
    )
    if not isinstance(key, rsa.RSAPrivateKey):
        raise ConfigError("Kalshi private key must be an RSA private key")
    return key


def load_private_key_from_file(
    private_key_path: str,
    passphrase: str | None = None,
) -> RSAPrivateKey:
    """Load an RSA private key from a filesystem path."""
    path = Path(private_key_path).expanduser()
    if not path.exists():
        raise ConfigError("Kalshi private key file does not exist", {"path": str(path)})
    return load_private_key_from_pem(path.read_text(encoding="utf-8"), passphrase)


def load_kalshi_private_key(settings: Settings) -> RSAPrivateKey:
    """Load the Kalshi private key from configured PEM text or path."""
    if settings.KALSHI_PRIVATE_KEY_PEM:
        return load_private_key_from_pem(settings.KALSHI_PRIVATE_KEY_PEM, settings.KALSHI_PASSPHRASE)
    if settings.KALSHI_PRIVATE_KEY_PATH:
        return load_private_key_from_file(settings.KALSHI_PRIVATE_KEY_PATH, settings.KALSHI_PASSPHRASE)
    raise ConfigError("Kalshi private key is required for authenticated requests")


def unsigned_path(path: str) -> str:
    """Return the URL path without query parameters for Kalshi signing."""
    parsed = urlsplit(path)
    return parsed.path or path.split("?", 1)[0]


def sign_kalshi_request(
    private_key: RSAPrivateKey,
    timestamp_ms: str,
    method: str,
    path: str,
) -> str:
    """Sign a Kalshi request using RSA-PSS with SHA256."""
    message = f"{timestamp_ms}{method.upper()}{unsigned_path(path)}".encode("utf-8")
    signature = private_key.sign(
        message,
        padding.PSS(
            mgf=padding.MGF1(hashes.SHA256()),
            salt_length=padding.PSS.DIGEST_LENGTH,
        ),
        hashes.SHA256(),
    )
    return base64.b64encode(signature).decode("utf-8")


def build_kalshi_auth_headers(
    api_key_id: str,
    private_key: RSAPrivateKey,
    method: str,
    path: str,
    timestamp_ms: str | None = None,
) -> dict[str, str]:
    """Build Kalshi authentication headers for an HTTP request."""
    timestamp = timestamp_ms or current_timestamp_ms()
    return {
        "KALSHI-ACCESS-KEY": api_key_id,
        "KALSHI-ACCESS-TIMESTAMP": timestamp,
        "KALSHI-ACCESS-SIGNATURE": sign_kalshi_request(private_key, timestamp, method, path),
    }
