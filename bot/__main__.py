import asyncio
import logging
import signal
import sys

import discord
from loguru import logger

from .client import CostBot
from .config import Settings, load_settings

log = logging.getLogger("bot")


async def run(settings: Settings) -> None:
    bot = CostBot(settings)

    # Docker stops containers with SIGTERM. Python ignores it when running as PID 1 (as in our
    # container), so without a handler Docker waits 10s and then kills the bot mid-connection.
    closing: set[asyncio.Task[None]] = set()

    def request_shutdown() -> None:
        log.info("Received SIGTERM, shutting down")
        task = asyncio.create_task(bot.close())
        closing.add(task)
        task.add_done_callback(closing.discard)

    try:
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, request_shutdown)
    except NotImplementedError:  # Windows has no loop signal handlers
        pass

    # Ctrl+C (SIGINT) is handled by asyncio.run, which cancels this task; `async with` closes the bot.
    async with bot:
        await bot.start(settings.discord_token)


def main() -> None:
    discord.utils.setup_logging(level=logging.INFO)
    # ambr-py and enka-py log every request through loguru at DEBUG; keep the console readable.
    logger.remove()
    logger.add(sys.stderr, level="WARNING")

    try:
        asyncio.run(run(load_settings()))
    except KeyboardInterrupt:
        pass
    log.info("Bot stopped")


if __name__ == "__main__":
    main()
