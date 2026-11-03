import logging
import sys

import discord
from loguru import logger

from .client import CostBot
from .env.config import load_settings


def main() -> None:
    discord.utils.setup_logging(level=logging.INFO)
    # ambr-py and enka-py log every request through loguru at DEBUG; keep the console readable.
    logger.remove()
    logger.add(sys.stderr, level="WARNING")

    settings = load_settings()
    bot = CostBot(settings)
    bot.run(settings.discord_token, log_handler=None)


if __name__ == "__main__":
    main()
