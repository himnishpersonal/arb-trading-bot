"""Single-process app entrypoint for API and trade loop."""

from __future__ import annotations

import asyncio
import signal

import uvicorn

from arb_bot.clients.kalshi import KalshiClient
from arb_bot.clients.polymarket import PolymarketClient
from arb_bot.config import get_settings
from arb_bot.db.engine import engine, init_db
from arb_bot.execution import get_executor_name
from arb_bot.api.app import create_app
from arb_bot.runtime import SharedBotState, TradeLoopRunner


async def run_app() -> None:
    """Run the API and trade loop in one process."""
    settings = get_settings()
    mode = get_executor_name(settings)
    await init_db()

    shared_state = SharedBotState(mode=mode)
    kalshi_client = KalshiClient(settings=settings)
    polymarket_client = PolymarketClient(settings=settings)
    loop_runner = TradeLoopRunner(
        shared_state,
        settings=settings,
        kalshi_client=kalshi_client,
        polymarket_client=polymarket_client,
    )
    app = create_app(shared_state)
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=settings.API_HOST,
            port=settings.API_PORT,
            log_level=settings.LOG_LEVEL.lower(),
        ),
    )

    stop_event = asyncio.Event()

    def _request_stop() -> None:
        stop_event.set()
        server.should_exit = True

    running_loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            running_loop.add_signal_handler(sig, _request_stop)
        except NotImplementedError:
            pass

    api_task = asyncio.create_task(server.serve())
    loop_task = asyncio.create_task(loop_runner.run_forever())
    stop_task = asyncio.create_task(stop_event.wait())
    done, pending = await asyncio.wait(
        {api_task, loop_task, stop_task},
        return_when=asyncio.FIRST_COMPLETED,
    )
    for task in done:
        if task is not stop_task:
            task.result()
    await loop_runner.stop()
    server.should_exit = True
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    await kalshi_client.close()
    await engine.dispose()


def main() -> None:
    """Synchronous module entrypoint."""
    asyncio.run(run_app())


if __name__ == "__main__":
    main()
