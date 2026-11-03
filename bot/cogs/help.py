from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.app_commands import Group
from discord.ext import commands
from ..util.perms import is_admin

from ..help_view import HelpView, overview_embed

if TYPE_CHECKING:
    from ..client import CostBot

HIDDEN_CATEGORIES = {"dev", "help"}

class HelpCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    def categories(self, guild) -> dict[str, tuple[app_commands.Command | app_commands.Group, list[app_commands.Command]]]:
        """
        Walk command tree to find all categories and commands
        """
        found = {}
        for top in [*self.bot.tree.get_commands(guild=guild), *self.bot.tree.get_commands()]:
            if top.name in found or top.name in HIDDEN_CATEGORIES:
                continue
            cmds = [c for c in top.walk_commands() if isinstance(c, app_commands.Command)] \
                if isinstance(top, app_commands.Group) else [top]
            found[top.name] = (top, cmds)
        return found

    async def can_use_category(self, category: app_commands.Command | app_commands.Group,
                               interaction: discord.Interaction) -> bool:
        in_guild = interaction.guild is not None
        match category.name:
            case "cost" | "help":
                return True
            case "editors":
                return in_guild and await is_admin(interaction)
            case "exception":
                # Everyone can use /exception list
                return in_guild
            case "dev":
                return in_guild and await self.bot.is_owner(interaction.user)
        return False

    async def can_use(self, cmd: app_commands.Command, interaction: discord.Interaction) -> bool:
        category = cmd.root_parent or cmd
        if not await self.can_use_category(category, interaction):
            return False
        if category.name == "exception" and cmd.name != "list":
            return await self.bot.can_edit_exceptions(interaction)
        return True

    @app_commands.command(name="help", description="Browse the bot's commands")
    async def help(self, interaction: discord.Interaction) -> None:
        allowed_categories = {}
        for name, (top, cmds) in self.categories(interaction.guild).items():
            if await self.can_use_category(top, interaction):
                allowed_categories[name] = (top, cmds)
        view = HelpView(self, allowed_categories, owner_id=interaction.user.id)
        await interaction.response.send_message(embed=overview_embed(allowed_categories), view=view, ephemeral=True)
        view.message = await interaction.original_response()

async def setup(bot) -> None:
    await bot.add_cog(HelpCog(bot))