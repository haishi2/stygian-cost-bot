"""Cost-exception management (/exception) and editor management (/editors).

Who can do what:
    - Bot owner (OWNER_IDS / application owner): everything, including global exceptions and reload.
    - Server admins (Manage Server): manage this server's editors and exceptions.
    - Editors (added by admins via /editors): manage this server's exceptions.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Literal

import discord
from discord import app_commands
from discord.ext import commands

from ..costs import CostException, fmt, norm
from ..embeds import COLOR, error_embed
from ..gamedata import GameData

if TYPE_CHECKING:
    from ..client import CostBot

Scope = Literal["server", "global"]
Cost = app_commands.Range[float, -10.0, 10.0]


async def _require_editor(interaction: discord.Interaction) -> bool:
    bot: CostBot = interaction.client  # type: ignore[assignment]
    if await bot.can_edit_exceptions(interaction):
        return True
    raise app_commands.CheckFailure(
        "Only server admins and editors they've added (`/editors add`) can change cost exceptions."
    )


async def _require_admin(interaction: discord.Interaction) -> bool:
    bot: CostBot = interaction.client  # type: ignore[assignment]
    if await bot.is_owner(interaction.user):
        return True
    if isinstance(interaction.user, discord.Member) and interaction.user.guild_permissions.manage_guild:
        return True
    raise app_commands.CheckFailure("Only server admins (Manage Server) can manage editors.")


async def _require_owner(interaction: discord.Interaction) -> bool:
    bot: CostBot = interaction.client  # type: ignore[assignment]
    if await bot.is_owner(interaction.user):
        return True
    raise app_commands.CheckFailure("Only the bot developer can do this.")


def _exception_line(exc: CostException) -> str:
    scope = "server" if exc.scope == "guild" else "global"
    note = f" — {exc.note}" if exc.note else ""
    return f"`{exc.id}` · {scope} · {exc.describe()}{note}"


class AdminCog(commands.Cog):
    exception = app_commands.Group(
        name="exception", description="Manage cost exceptions", guild_only=True
    )
    editors = app_commands.Group(
        name="editors",
        description="Choose who can manage cost exceptions in this server",
        guild_only=True,
        default_permissions=discord.Permissions(manage_guild=True),
    )

    def __init__(self, bot: CostBot) -> None:
        self.bot = bot

    # ----- shared helpers --------------------------------------------------------------------

    async def _store(
        self,
        interaction: discord.Interaction,
        scope: Scope,
        **fields,
    ) -> None:
        if scope == "global" and not await self.bot.is_owner(interaction.user):
            await interaction.response.send_message(
                embed=error_embed("Only the bot developer can add global exceptions. Use scope `server`."),
                ephemeral=True,
            )
            return

        exc, replaced = await self.bot.exceptions.upsert(
            scope="global" if scope == "global" else "guild",
            guild_id=interaction.guild_id,
            added_by=interaction.user.id,
            **fields,
        )
        description = _exception_line(exc)
        if replaced is not None:
            description += f"\nReplaced `{replaced.id}` (was {fmt(replaced.cost)})."
        embed = discord.Embed(title="Exception saved", description=description, color=COLOR)
        await interaction.response.send_message(embed=embed)

    def _character(self, name: str) -> str | None:
        info = self.bot.gamedata.resolve_character(name, self.bot.rules.aliases)
        return info.name if info else None

    async def _unknown(self, interaction: discord.Interaction, kind: str, value: str) -> None:
        await interaction.response.send_message(
            embed=error_embed(f"Couldn't find a {kind} called `{value}`."), ephemeral=True
        )

    async def character_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        names = GameData.search(self.bot.gamedata.character_names, current)
        return [app_commands.Choice(name=n, value=n) for n in names]

    async def weapon_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        names = GameData.search(self.bot.gamedata.weapon_names, current)
        return [app_commands.Choice(name=n, value=n) for n in names]

    # ----- /exception ------------------------------------------------------------------------

    @exception.command(name="constellation", description="Override the cost of one constellation (e.g. Ayato C3 → 0)")
    @app_commands.describe(
        character="Character name",
        constellation="Which constellation (1-6)",
        cost="Cost of that constellation instead of the default",
        note="Why (shown in breakdowns)",
        scope="This server only, or every server (developer only)",
    )
    @app_commands.autocomplete(character=character_autocomplete)
    @app_commands.check(_require_editor)
    async def add_constellation(
        self,
        interaction: discord.Interaction,
        character: str,
        constellation: app_commands.Range[int, 1, 6],
        cost: Cost,
        note: str | None = None,
        scope: Scope = "server",
    ) -> None:
        name = self._character(character)
        if name is None:
            await self._unknown(interaction, "character", character)
            return
        await self._store(
            interaction, scope, type="constellation", character=name,
            constellation=constellation, cost=cost, note=note or "",
        )

    @exception.command(name="base", description="Override a character's base cost")
    @app_commands.describe(
        character="Character name",
        cost="Base cost instead of the default",
        note="Why (shown in breakdowns)",
        scope="This server only, or every server (developer only)",
    )
    @app_commands.autocomplete(character=character_autocomplete)
    @app_commands.check(_require_editor)
    async def add_base(
        self,
        interaction: discord.Interaction,
        character: str,
        cost: Cost,
        note: str | None = None,
        scope: Scope = "server",
    ) -> None:
        name = self._character(character)
        if name is None:
            await self._unknown(interaction, "character", character)
            return
        await self._store(interaction, scope, type="base", character=name, cost=cost, note=note or "")

    @exception.command(name="weapon", description="Override a weapon's cost, for everyone or one character")
    @app_commands.describe(
        weapon="Weapon name",
        cost="Weapon cost instead of the default",
        character="Only when held by this character (leave empty for everyone)",
        note="Why (shown in breakdowns)",
        scope="This server only, or every server (developer only)",
    )
    @app_commands.autocomplete(weapon=weapon_autocomplete, character=character_autocomplete)
    @app_commands.check(_require_editor)
    async def add_weapon(
        self,
        interaction: discord.Interaction,
        weapon: str,
        cost: Cost,
        character: str | None = None,
        note: str | None = None,
        scope: Scope = "server",
    ) -> None:
        weapon_info = self.bot.gamedata.resolve_weapon(weapon)
        if weapon_info is None:
            await self._unknown(interaction, "weapon", weapon)
            return
        name = None
        if character:
            name = self._character(character)
            if name is None:
                await self._unknown(interaction, "character", character)
                return
        await self._store(
            interaction, scope, type="weapon", weapon=weapon_info.name,
            character=name, cost=cost, note=note or "",
        )

    @exception.command(name="remove", description="Remove a cost exception by id")
    @app_commands.describe(exception_id="The exception id shown in /exception list")
    @app_commands.rename(exception_id="id")
    @app_commands.check(_require_editor)
    async def remove(self, interaction: discord.Interaction, exception_id: str) -> None:
        exception_id = exception_id.strip().strip("`")
        is_owner = await self.bot.is_owner(interaction.user)
        target = self.bot.exceptions.find(exception_id, interaction.guild_id)
        if target is not None and target.scope == "global" and not is_owner:
            await interaction.response.send_message(
                embed=error_embed("That's a global exception; only the bot developer can remove it."),
                ephemeral=True,
            )
            return
        removed = await self.bot.exceptions.remove(
            exception_id, guild_id=interaction.guild_id, allow_global=is_owner
        )
        if removed is None:
            await interaction.response.send_message(
                embed=error_embed(f"No exception with id `{exception_id}`."), ephemeral=True
            )
            return
        embed = discord.Embed(title="Exception removed", description=_exception_line(removed), color=COLOR)
        await interaction.response.send_message(embed=embed)

    @remove.autocomplete("exception_id")
    async def remove_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        key = norm(current)
        choices = []
        for exc in self.bot.exceptions.applicable(interaction.guild_id):
            label = f"{exc.id} · {exc.describe()}"[:100]
            if key in norm(label):
                choices.append(app_commands.Choice(name=label, value=exc.id))
        return choices[:25]

    @exception.command(name="list", description="Show the cost exceptions that apply in this server")
    @app_commands.describe(character="Only show exceptions for this character")
    @app_commands.autocomplete(character=character_autocomplete)
    async def list_(self, interaction: discord.Interaction, character: str | None = None) -> None:
        exceptions = self.bot.exceptions.applicable(interaction.guild_id)
        if character:
            name = self._character(character) or character
            exceptions = [e for e in exceptions if norm(e.character or "") == norm(name)]
        if not exceptions:
            await interaction.response.send_message("No cost exceptions apply here.", ephemeral=True)
            return

        lines = [_exception_line(e) for e in exceptions]
        description = ""
        for i, line in enumerate(lines):
            if len(description) + len(line) + 1 > 3900:
                description += f"\n…and {len(lines) - i} more"
                break
            description += line + "\n"
        embed = discord.Embed(title="Cost exceptions", description=description, color=COLOR)
        embed.set_footer(text="Server exceptions override global ones for the same target.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @exception.command(name="reload", description="Reload rules, exceptions and editors from disk (developer only)")
    @app_commands.check(_require_owner)
    async def reload(self, interaction: discord.Interaction) -> None:
        try:
            self.bot.reload_files()
        except (OSError, ValueError, KeyError, json.JSONDecodeError) as e:
            await interaction.response.send_message(
                embed=error_embed(f"Reload failed (fix the file and try again):\n```{e}```"), ephemeral=True
            )
            return
        await interaction.response.send_message("Reloaded rules.json, exceptions.json and editors.json.", ephemeral=True)

    # ----- /editors --------------------------------------------------------------------------

    @editors.command(name="add", description="Allow a user to manage cost exceptions in this server")
    @app_commands.check(_require_admin)
    async def editors_add(self, interaction: discord.Interaction, user: discord.Member) -> None:
        assert interaction.guild_id is not None
        added = await self.bot.editors.add(interaction.guild_id, user.id)
        message = f"{user.mention} can now manage cost exceptions." if added else f"{user.mention} is already an editor."
        await interaction.response.send_message(message, ephemeral=True)

    @editors.command(name="remove", description="Stop a user from managing cost exceptions")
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
