from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from ..help_view import HelpView, overview_embed

if TYPE_CHECKING:
    from ..client import CostBot


class HelpCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    def categories(self, guild) -> dict[str, tuple[app_commands.Command | app_commands.Group, list[app_commands.Command]]]:
        """
        Walk command tree to find all categories and commands
        """
        found = {}
        for top in [*self.bot.tree.get_commands(guild=guild), *self.bot.tree.get_commands()]:
            if top.name in found or top.name == "dev":
                continue
            cmds = [c for c in top.walk_commands() if isinstance(c, app_commands.Command)] \
                if isinstance(top, app_commands.Group) else [top]
            found[top.name] = (top, cmds)
        return found

    async def can_use(self, cmd: app_commands.Command, interaction: discord.Interaction) -> bool:
        bot: CostBot = self.bot
        root = cmd.root_parent.name if cmd.root_parent else None
        in_guild = interaction.guild is not None

        match root:
            case "cost" | "help":
                return True
            case "editors":
                return in_guild and (await bot.is_owner(interaction.user) or interaction.user.guild_permissions.manage_guild)
            case "exception":
                if not in_guild:
                    return False
                return cmd.name == "list" or await bot.can_edit_exceptions(interaction)
        return False

    @app_commands.command(name="help", description="Browse the bot's commands")
    async def help(self, interaction: discord.Interaction) -> None:
        visible = {}
        for name, (top, cmds) in self.categories(interaction.guild).items():
            allowed = [c for c in cmds if await self.can_use(c, interaction)]
            if allowed:
                visible[name] = (top, allowed)
        view = HelpView(self, visible, owner_id=interaction.user.id)
        await interaction.response.send_message(embed=overview_embed(visible), view=view, ephemeral=True)
        view.message = await interaction.original_response()

async def setup(bot) -> None:
    await bot.add_cog(HelpCog(bot))