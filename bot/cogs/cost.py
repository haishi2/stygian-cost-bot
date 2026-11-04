from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from ..cost.costs import BuildInput, norm
from ..embeds import breakdown_embed, error_embed
from ..services.enka_service import ShowcaseError
from ..objects.gamedata import GameData
from ..views.manual_view import ManualCostView

if TYPE_CHECKING:
    import enka

    from ..client import CostBot

SHOWCASE_HINT = (
    "Characters must be in the in-game **Character Showcase** with **Show Character Details** on. "
    "After changing it in-game, the showcase can take a few minutes to update."
)


class CostCog(commands.Cog):
    cost = app_commands.Group(name="cost", description="Calculate character and team costs")

    def __init__(self, bot: CostBot) -> None:
        self.bot = bot

    @cost.command(name="manual", description="Calculate cost for a list of characters")
    async def manual(self, interaction: discord.Interaction) -> None:
        view = ManualCostView(self.bot, owner_id=interaction.user.id, guild_id=interaction.guild_id)
        await interaction.response.send_message(embed=view.embed(), view=view, ephemeral=True)
        view.message = await interaction.original_response()

    @cost.command(name="uid", description="Calculate costs from a player's in game showcase")
    @app_commands.describe(
        uid="Genshin Impact UID. Leave empty to use the one you linked with /uid link.",
        characters="Comma-separated character names. Leave empty to display entire showcase.",
    )
    async def uid(self, interaction: discord.Interaction, uid: str | None = None, characters: str | None = None) -> None:
        if uid is None:
            linked = self.bot.uids.get(interaction.user.id)
            if linked is None:
                link = self.bot.command_mentions.get("uid link", "`/uid link`")
                await interaction.response.send_message(
                    embed=error_embed(f"Enter a `uid`, or link a uid with {link}.", title="No UID given"),
                    ephemeral=True,
                )
                return
            uid = str(linked)

        requested, unknown = self._parse_requested(characters)
        if characters and not requested:
            await interaction.response.send_message(
                embed=error_embed(
                    f"None of these matched a character: {', '.join(f'`{u}`' for u in unknown)}",
                    title="Unknown characters",
                ),
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=True)
        try:
            showcase, cached = await self.bot.enka.fetch_showcase(uid)
        except ShowcaseError as e:
            await interaction.followup.send(embed=error_embed(e.message, title="Couldn't load that profile"))
            return

        player = showcase.player
        nickname = player.nickname or "Traveller"
        if not showcase.characters:
            if player.showcase_characters:
                message = f"{nickname} has characters in their showcase, but **Show Character Details** is turned off in-game."
            else:
                message = f"{nickname}'s Character Showcase is empty."
            await interaction.followup.send(
                embed=error_embed(f"{message}\n\n{SHOWCASE_HINT}", title="No character details available")
            )
            return

        builds = [self._build_from_enka(c) for c in showcase.characters]
        warnings: list[str] = []
        if unknown:
            warnings.append(f"Didn't recognise: {', '.join(f'`{u}`' for u in unknown)}")

        if requested:
            by_name = {norm(b.character): b for b in builds}
            selected = [by_name[norm(name)] for name in requested if norm(name) in by_name]
            missing = [name for name in requested if norm(name) not in by_name]
            if not selected:
                on_profile = ", ".join(b.character for b in builds)
                await interaction.followup.send(
                    embed=error_embed(
                        f"None of the requested characters are in {nickname}'s showcase.\n"
                        f"**Showcase:** {on_profile}\n\n{SHOWCASE_HINT}",
                        title="Characters not on profile",
                    )
                )
                return
            if missing:
                warnings.append(f"Not in {nickname}'s showcase: {', '.join(missing)}. {SHOWCASE_HINT}")
            builds = selected

        results = self.bot.calculate(builds, interaction.guild_id)
        footer = f"UID {uid} · AR {player.level} · Data from Enka.Network"
        if cached:
            ttl = await self.bot.enka.ttl_remaining(uid)
            footer += f" · cached{f', refreshes in {ttl}s' if ttl else ''}"
        embed = breakdown_embed(
            f"{nickname}'s character costs", results, self.bot.icons, warnings=warnings, footer=footer
        )
        await interaction.followup.send(embed=embed)

    @uid.autocomplete("characters")
    async def characters_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        # Complete the last comma-separated entry, keeping the ones already typed.
        head, sep, last = current.rpartition(",")
        prefix = f"{head.strip()}, " if sep else ""
        choices = []
        for name in GameData.search(self.bot.gamedata.character_names, last.strip()):
            value = prefix + name
            if len(value) <= 100:
                choices.append(app_commands.Choice(name=value, value=value))
        return choices

    def _parse_requested(self, characters: str | None) -> tuple[list[str], list[str]]:
        requested: list[str] = []
        unknown: list[str] = []
        for token in (characters or "").split(","):
            token = token.strip()
            if not token:
                continue
            info = self.bot.gamedata.resolve_character(token, self.bot.rules.aliases)
            if info is None:
                unknown.append(token)
            elif info.name not in requested:
                requested.append(info.name)
        return requested, unknown

    def _build_from_enka(self, character: enka.gi.Character) -> BuildInput:
        gamedata = self.bot.gamedata
        info = gamedata.character_by_avatar(character.id)
        weapon = character.weapon
        weapon_info = gamedata.weapon(weapon.item_id)
        return BuildInput(
            # Prefer Ambr's names so rules/exceptions match; fall back to Enka's for brand-new characters.
            character=info.name if info else (character.name or f"Unknown ({character.id})"),
            rarity=info.rarity if info else character.rarity,
            constellation=sum(1 for c in character.constellations if c.unlocked),
            weapon=weapon_info.name if weapon_info else weapon.name,
            weapon_rarity=weapon_info.rarity if weapon_info else weapon.rarity,
            refinement=weapon.refinement,
            character_id=info.id if info else None,
            weapon_id=weapon.item_id,
        )


async def setup(bot: CostBot) -> None:
    await bot.add_cog(CostCog(bot))
