"""The exception commands, shared by server-scoped /exception and owner-only /dev exception.

Not an extension itself: admin.py and owner.py each create one ExceptionCommands group.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

import discord
from discord import app_commands

from ..cost.costs import CostException, fmt, norm
from ..embeds import COLOR, error_embed
from ..objects.gamedata import GameData

if TYPE_CHECKING:
    from ..client import CostBot

Scope = Literal["guild", "global"]
Cost = app_commands.Range[float, -10.0, 10.0]


def exception_line(exc: CostException) -> str:
    scope = "server" if exc.scope == "guild" else "global"
    note = f" — {exc.note}" if exc.note else ""
    return f"`{exc.id}` · {scope} · {exc.describe()}{note}"


class ExceptionCommands(app_commands.Group):
    """constellation / base / weapon / remove / list for one scope.

    guild:  this server's exceptions. Editors manage them; `list` is open to everyone and also
            shows the global exceptions that apply here.
    global: exceptions for every server. Bot owners only.
    """

    def __init__(self, bot: CostBot, *, scope: Scope, **kwargs) -> None:
        super().__init__(**kwargs)
        self.bot = bot
        self.scope: Scope = scope

    @property
    def _where(self) -> str:
        return "this server" if self.scope == "guild" else "every server"

    # discord.py only runs the check of the group a command is defined in, not its parent's,
    # so the owner check for /dev exception has to live here too.
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if self.scope == "global":
            if await self.bot.is_owner(interaction.user):
                return True
            raise app_commands.CheckFailure("Only the bot developer can manage global exceptions.")
        if interaction.command is not None and interaction.command.name == "list":
            return True
        if await self.bot.can_edit_exceptions(interaction):
            return True
        raise app_commands.CheckFailure(
            "You do not have permissions to add exceptions. Only server admins and editors can change cost exceptions."
        )

    # ----- helpers ---------------------------------------------------------------------------

    def _in_scope(self, guild_id: int | None) -> list[CostException]:
        return self.bot.exceptions.scoped(self.scope, guild_id)

    def _character(self, name: str) -> str | None:
        info = self.bot.gamedata.resolve_character(name, self.bot.rules.aliases)
        return info.name if info else None

    async def _unknown(self, interaction: discord.Interaction, kind: str, value: str) -> None:
        await interaction.response.send_message(
            embed=error_embed(f"Couldn't find a {kind} called `{value}`."), ephemeral=True
        )

    async def _store(self, interaction: discord.Interaction, **fields) -> None:
        exc, replaced = await self.bot.exceptions.upsert(
            scope=self.scope, guild_id=interaction.guild_id, added_by=interaction.user.id, **fields
        )
        description = exception_line(exc)
        if replaced is not None:
            description += f"\nReplaced `{replaced.id}` (was {fmt(replaced.cost)})."
        embed = discord.Embed(title="Exception saved", description=description, color=COLOR)
        await interaction.response.send_message(embed=embed, ephemeral=True)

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

    # ----- commands --------------------------------------------------------------------------

    @app_commands.command(name="constellation", description="Override the cost of one constellation (e.g. Ayato C3 → 0)")
    @app_commands.describe(
        character="Character name",
        constellation="Which constellation (1-6)",
        cost="Cost of that constellation instead of the default",
        note="Reason (shown in breakdowns)",
    )
    @app_commands.autocomplete(character=character_autocomplete)
    async def add_constellation(
        self,
        interaction: discord.Interaction,
        character: str,
        constellation: app_commands.Range[int, 1, 6],
        cost: Cost,
        note: str | None = None,
    ) -> None:
        name = self._character(character)
        if name is None:
            await self._unknown(interaction, "character", character)
            return
        await self._store(
            interaction, type="constellation", character=name,
            constellation=constellation, cost=cost, note=note or "",
        )

    @app_commands.command(name="base", description="Override a character's base cost")
    @app_commands.describe(character="Character name", cost="Base cost instead of the default", note="Reason (shown in breakdowns)")
    @app_commands.autocomplete(character=character_autocomplete)
    async def add_base(
        self, interaction: discord.Interaction, character: str, cost: Cost, note: str | None = None
    ) -> None:
        name = self._character(character)
        if name is None:
            await self._unknown(interaction, "character", character)
            return
        await self._store(interaction, type="base", character=name, cost=cost, note=note or "")

    @app_commands.command(name="weapon", description="Override a weapon's cost, for everyone or one character")
    @app_commands.describe(
        weapon="Weapon name",
        cost="Weapon cost instead of the default",
        character="Character to limit the exception to. Leave blank to limit for all characters.",
        note="Reason (shown in breakdowns)",
    )
    @app_commands.autocomplete(weapon=weapon_autocomplete, character=character_autocomplete)
    async def add_weapon(
        self,
        interaction: discord.Interaction,
        weapon: str,
        cost: Cost,
        character: str | None = None,
        note: str | None = None,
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
            interaction, type="weapon", weapon=weapon_info.name, character=name, cost=cost, note=note or "",
        )

    @app_commands.command(name="remove", description="Remove a cost exception by id")
    @app_commands.describe(exception_id="The exception id, found in /exception list")
    @app_commands.rename(exception_id="id")
    async def remove(self, interaction: discord.Interaction, exception_id: str) -> None:
        exception_id = exception_id.strip().strip("`")
        removed = await self.bot.exceptions.remove(exception_id, scope=self.scope, guild_id=interaction.guild_id)
        if removed is not None:
            embed = discord.Embed(title="Exception removed", description=exception_line(removed), color=COLOR)
            await interaction.response.send_message(embed=embed)
            return

        if self.scope == "guild" and any(e.id == exception_id for e in self.bot.exceptions.scoped("global", None)):
            message = "You do not have permission to remove this exception."
        else:
            message = f"No exception with id `{exception_id}` in {self._where}."
        await interaction.response.send_message(embed=error_embed(message), ephemeral=True)

    @remove.autocomplete("exception_id")
    async def remove_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        key = norm(current)
        choices = []
        for exc in self._in_scope(interaction.guild_id):
            label = f"{exc.id} · {exc.describe()}"[:100]
            if key in norm(label):
                choices.append(app_commands.Choice(name=label, value=exc.id))
        return choices[:25]

    @app_commands.command(name="list", description="Show cost exceptions")
    @app_commands.describe(character="Only show exceptions for this character")
    @app_commands.autocomplete(character=character_autocomplete)
    async def list_(self, interaction: discord.Interaction, character: str | None = None) -> None:
        # In a server, show everything that applies there (global + this server's).
        if self.scope == "guild":
            exceptions = self.bot.exceptions.applicable(interaction.guild_id)
        else:
            exceptions = self._in_scope(None)
        if character:
            name = self._character(character) or character
            exceptions = [e for e in exceptions if norm(e.character or "") == norm(name)]
        if not exceptions:
            await interaction.response.send_message("No cost exceptions found.")
            return

        lines = [exception_line(e) for e in exceptions]
        description = ""
        for i, line in enumerate(lines):
            if len(description) + len(line) + 1 > 3900:
                description += f"\n…and {len(lines) - i} more"
                break
            description += line + "\n"
        title = "Cost exceptions" if self.scope == "guild" else "Global cost exceptions"
        embed = discord.Embed(title=title, description=description, color=COLOR)
        embed.set_footer(text="Server exceptions override global ones for the same target.")
        await interaction.response.send_message(embed=embed)
