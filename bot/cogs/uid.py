"""Linking a Genshin UID to a Discord account, so /cost uid can be run without typing it.

    /uid link <uid>     link (or replace) your UID; checked against Enka when it's reachable
    /uid unlink         remove your linked UID
    /uid show           show your linked UID
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from ..embeds import error_embed
from ..services.enka_service import ShowcaseError

if TYPE_CHECKING:
    from ..client import CostBot


class UidCog(commands.Cog):
    uid = app_commands.Group(name="uid", description="Link Genshin UID to discord account")

    def __init__(self, bot: CostBot) -> None:
        self.bot = bot

    def _mention(self, name: str) -> str:
        return self.bot.command_mentions.get(name, f"`/{name}`")

    @uid.command(name="link", description="Link Genshin UID to discord account")
    @app_commands.describe(uid="Your Genshin Impact UID")
    async def link(self, interaction: discord.Interaction, uid: str) -> None:
        uid = uid.strip()
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            showcase, _ = await self.bot.enka.fetch_showcase(uid)
        except ShowcaseError as e:
            # A bad or unknown UID can't be linked; if Enka is just down, link it anyway.
            if not e.retryable:
                await interaction.followup.send(embed=error_embed(e.message, title="Couldn't link that UID"))
                return
            player = f"**{uid}**"
            note = f"\n-# Couldn't check uid with Enka right now: {e.message}"
        else:
            player = f"**{uid}** ({showcase.player.nickname or 'Traveller'})"
            note = ""

        previous = await self.bot.uids.set(interaction.user.id, int(uid))
        if previous == int(uid):
            message = f"{player} is already linked to your account."
        else:
            message = f"Linked {player}."
            if previous is not None:
                message += f" Replaced **{previous}** with {player}."
        message += f"\nLeave `uid` empty in {self._mention('cost uid')} to use this saved UID.{note}"
        await interaction.followup.send(message)

    @uid.command(name="unlink", description="Remove the Genshin UID linked to your Discord account")
    async def unlink(self, interaction: discord.Interaction) -> None:
        removed = await self.bot.uids.remove(interaction.user.id)
        message = f"Unlinked **{removed}**." if removed is not None else "You don't have a linked UID."
        await interaction.response.send_message(message, ephemeral=True)

    @uid.command(name="show", description="Show the Genshin UID linked to your Discord account")
    async def show(self, interaction: discord.Interaction) -> None:
        linked = self.bot.uids.get(interaction.user.id)
        if linked is None:
            message = f"You don't have a linked UID. Link one with {self._mention('uid link')}."
        else:
            message = f"Your linked UID is **{linked}**."
        await interaction.response.send_message(message, ephemeral=True)


async def setup(bot: CostBot) -> None:
    await bot.add_cog(UidCog(bot))
