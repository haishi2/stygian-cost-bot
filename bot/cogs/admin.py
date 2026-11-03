"""Server-level management: this server's cost exceptions (/exception) and its editors (/editors).

Who can do what:
    - Server admins (Manage Server) and the bot owner: manage this server's editors and exceptions.
    - Editors (added by admins via /editors): manage this server's exceptions.
    - Everyone: /exception list.
Global exceptions and file reloads are owner-only and live in /dev (see owner.py).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from .exception_commands import ExceptionCommands

if TYPE_CHECKING:
    from ..client import CostBot


async def _require_admin(interaction: discord.Interaction) -> bool:
    bot: CostBot = interaction.client  # type: ignore[assignment]
    if await bot.is_owner(interaction.user):
        return True
    if isinstance(interaction.user, discord.Member) and interaction.user.guild_permissions.manage_guild:
        return True
    raise app_commands.CheckFailure("Only server admins (Manage Server permissions) can manage editors.")


class AdminCog(commands.Cog):
    editors = app_commands.Group(
        name="editors",
        description="Manage users who can update cost exceptions in this server",
        guild_only=True,
        default_permissions=discord.Permissions(manage_guild=True),
    )

    def __init__(self, bot: CostBot) -> None:
        self.bot = bot

    @editors.command(name="add", description="Add a user that can manage cost exceptions in this server")
    @app_commands.check(_require_admin)
    async def editors_add(self, interaction: discord.Interaction, user: discord.Member) -> None:
        assert interaction.guild_id is not None
        added = await self.bot.editors.add(interaction.guild_id, user.id)
        message = f"{user.mention} can now manage cost exceptions." if added else f"{user.mention} is already an editor."
        await interaction.response.send_message(message, ephemeral=True)

    @editors.command(name="remove", description="Remove a user from users that can manage cost exceptions in this server")
    @app_commands.check(_require_admin)
    async def editors_remove(self, interaction: discord.Interaction, user: discord.Member) -> None:
        assert interaction.guild_id is not None
        removed = await self.bot.editors.remove(interaction.guild_id, user.id)
        message = f"{user.mention} is no longer an editor." if removed else f"{user.mention} wasn't an editor."
        await interaction.response.send_message(message, ephemeral=True)

    @editors.command(name="list", description="Show who can manage cost exceptions in this server")
    @app_commands.check(_require_admin)
    async def editors_list(self, interaction: discord.Interaction) -> None:
        assert interaction.guild_id is not None
        ids = self.bot.editors.editors(interaction.guild_id)
        if not ids:
            message = "No editors yet. Server admins can always manage exceptions; add others with `/editors add`."
        else:
            message = "**Editors:** " + ", ".join(f"<@{i}>" for i in ids)
        await interaction.response.send_message(message, ephemeral=True)


async def setup(bot: CostBot) -> None:
    await bot.add_cog(AdminCog(bot))
    bot.tree.add_command(
        ExceptionCommands(
            bot,
            scope="guild",
            name="exception",
            description="Manage this server's cost exceptions",
            guild_only=True,
        )
    )
