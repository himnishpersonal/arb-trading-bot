"""FastAPI app factory."""

from __future__ import annotations

from fastapi import FastAPI

from arb_bot.api.routes import build_router
from arb_bot.runtime.state import SharedBotState


def create_app(shared_state: SharedBotState) -> FastAPI:
    """Create the control API app."""
    app = FastAPI(title="arb-bot", version="0.1.0")
    app.state.shared_bot_state = shared_state
    app.include_router(build_router())
    return app
