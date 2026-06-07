"""Runtime JSON logging helpers."""

from __future__ import annotations

from typing import Any

import orjson


def log_json(payload: dict[str, Any]) -> None:
    """Print one JSON log line to stdout."""
    print(orjson.dumps(payload).decode("utf-8"), flush=True)
