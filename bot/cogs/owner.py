"""Owner-only commands (/dev), registered only in OWNER_GUILD_ID so no other server ever sees them.

    /dev exception constellation|base|weapon|remove|list   global exceptions (every server)
    /dev reload                                            re-read rules/exceptions/editors/UID files

Every command also checks Bot.is_owner, so a server admin who can see /dev still can't use it.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

import discord
from discord import app_commands

from ..embeds import error_embed
from .exception_commands import ExceptionCommands

if TYPE_CHECKING:
    from ..client import CostBot

log = logging.getLogger(__name__)


class DevCommands(app_commands.Group):
    def __init__(self, bot: CostBot) -> None:
        super().__init__(
            name="dev",
            description="Bot developer tools",
            guild_only=True,
            # Hide from non-admins to keep visbility low, real check occurs in interaction check
            default_permissions=discord.Permissions(administrator=True),
        )
        self.bot = bot
        self.add_command(
            ExceptionCommands(
                bot, scope="global", name="exception", description="Manage global cost exceptions (every server)"
            )
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if await self.bot.is_owner(interaction.user):
            return True
        raise app_commands.CheckFailure("Only the bot developer can do this.")

    @app_commands.command(name="reload", description="Reload rules, exceptions, editors and linked UIDs from disk")
    async def reload(self, interaction: discord.Interaction) -> None:
        try:
            self.bot.reload_files()
        except (OSError, ValueError, KeyError, json.JSONDecodeError) as e:
            await interaction.response.send_message(
                embed=error_embed(f"Reload failed (fix the file and try again):\n```{e}```"), ephemeral=True
            )
            return
        await interaction.response.send_message("Reloaded rules.json, exceptions.json, editors.json and discordUID.json.", ephemeral=True)


async def setup(bot: CostBot) -> None:
    guild_id = bot.settings.owner_guild_id
    if guild_id is None:
        log.info("OWNER_GUILD_ID is not set; /dev commands are disabled (edit the JSON files by hand instead)")
        return
    bot.tree.add_command(DevCommands(bot), guild=discord.Object(id=guild_id))
