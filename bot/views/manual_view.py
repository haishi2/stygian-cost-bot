"""Interactive team builder for /cost manual.

Layout (Discord allows five rows):
    1. element filter      2. character      3. constellation      4. weapon
    5. [Add] [Edit] [Undo] [Clear] [Share]

Editing: Edit swaps row 1 for a list of team members. Picking one loads it into the menus,
Add becomes Save (replaces that member) and Edit becomes Cancel.

Select menus hold at most 25 options, so long lists page in place via "previous/next page" options.
"""

from __future__ import annotations

import logging
import math
from typing import TYPE_CHECKING

import discord

from ..cost.costs import BuildInput, ExceptionSet, WeaponTier, calculate, constellation_costs, fmt, norm, weapon_cost
from ..embeds import breakdown_embed
from ..emojis import element_emoji_name
from ..objects.gamedata import ELEMENTS, TRAVELER_IDS, WEAPON_TYPES, CharacterInfo, WeaponInfo

if TYPE_CHECKING:
    from ..client import CostBot

log = logging.getLogger(__name__)

PAGE_SIZE = 23  # 25 options minus the two page-navigation entries
PREV_PAGE = "__prev__"
NEXT_PAGE = "__next__"
ALL_ELEMENTS = "__all__"
NO_OPTION = "__none__"  # placeholder value for disabled menus
KEYCAPS = ["0️⃣", "1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣"]
MAX_TEAM = 12
TIMEOUT_SECONDS = 600  # builder closes after 10 minutes without a click

WEAPON_ORDER = {
    WeaponTier.SIGNATURE: 0,
    WeaponTier.LIMITED_FIVE_STAR: 1,
    WeaponTier.STANDARD_FIVE_STAR: 2,
    WeaponTier.BELOW_FIVE_STAR: 3,
}


def _page_options(
    options: list[discord.SelectOption], page: int
) -> tuple[list[discord.SelectOption], int, int]:
    pages = max(1, math.ceil(len(options) / PAGE_SIZE))
    page = max(0, min(page, pages - 1))
    shown = options[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]
    if page > 0:
        shown.insert(0, discord.SelectOption(label=f"◀ Previous page ({page}/{pages})", value=PREV_PAGE))
    if page < pages - 1:
        shown.append(discord.SelectOption(label=f"Next page ({page + 2}/{pages}) ▶", value=NEXT_PAGE))
    return shown, page, pages


class ManualCostView(discord.ui.View):
    _exceptions: ExceptionSet

    def __init__(self, bot: CostBot, *, owner_id: int, guild_id: int | None) -> None:
        super().__init__(timeout=TIMEOUT_SECONDS)
        self.bot = bot
        self.owner_id = owner_id
        self.guild_id = guild_id
        self.message: discord.InteractionMessage | None = None
        # Discord only lets an interaction edit its message for 15 minutes, so the timeout edit goes
        # through the latest interaction that updated the builder rather than the original command.
        self._last_interaction: discord.Interaction | None = None

        self.element: str | None = None
        self.char_page = 0
        self.weapon_page = 0
        self.character: CharacterInfo | None = None
        self.constellation = 0
        self.weapon: WeaponInfo | None = None
        self.team: list[BuildInput] = []
        self.picking = False
        self.editing: int | None = None
        self.rebuild()

    # ----- state helpers -------------------------------------------------------------------

    @property
    def in_edit_mode(self) -> bool:
        return self.picking or self.editing is not None

    def _clear_selection(self) -> None:
        self.character = None
        self.constellation = 0
        self.weapon = None
        self.weapon_page = 0

    def start_editing(self, index: int) -> bool:
        """Load team member `index` into the menus. False if its character or weapon is unknown."""
        build = self.team[index]
        gamedata = self.bot.gamedata
        character = gamedata.character(build.character_id) if build.character_id else None
        weapon = gamedata.weapon(build.weapon_id) if build.weapon_id is not None else None
        if character is None or weapon is None:
            return False
        self.picking = False
        self.editing = index
        self.character, self.constellation, self.weapon = character, build.constellation, weapon
        self.element = character.element
        char_ids = [c.id for c in self.characters()]
        weapon_ids = [w.id for w in self.weapons()]
        self.char_page = char_ids.index(character.id) // PAGE_SIZE if character.id in char_ids else 0
        self.weapon_page = weapon_ids.index(weapon.id) // PAGE_SIZE if weapon.id in weapon_ids else 0
        return True

    def _build(self, character: CharacterInfo, constellation: int, weapon: WeaponInfo) -> BuildInput:
        return BuildInput(
            character=character.name,
            rarity=character.rarity,
            constellation=constellation,
            weapon=weapon.name,
            weapon_rarity=weapon.rarity,
            character_id=character.id,
            weapon_id=weapon.id,
        )

    def characters(self) -> list[CharacterInfo]:
        taken = {norm(b.character) for i, b in enumerate(self.team) if i != self.editing}
        return [
            c
            for c in self.bot.gamedata.characters
            # One Traveler per element is enough; both twins cost the same.
            if (self.element is None or c.element == self.element)
            and not (c.avatar_id in TRAVELER_IDS and c.avatar_id != min(TRAVELER_IDS))
            and norm(c.name) not in taken
        ]

    def weapons(self) -> list[WeaponInfo]:
        if self.character is None:
            return []
        rules = self.bot.rules
        name = self.character.name
        candidates = self.bot.gamedata.weapons_of_type(self.character.weapon_type)
        return sorted(
            candidates,
            key=lambda w: (WEAPON_ORDER[rules.weapon_tier(name, w.name, w.rarity)], -w.rarity, w.name),
        )

    # ----- rendering ------------------------------------------------------------------------

    def embed(self) -> discord.Embed:
        exceptions = self._exceptions
        results = [calculate(b, self.bot.rules, exceptions) for b in self.team]

        label = "**Selected:**" if self.editing is None else f"**Editing #{self.editing + 1}:**"
        if self.picking:
            intro = "Choose the team member to edit in the first menu, or press **Cancel**."
        elif self.character is None:
            intro = "Pick a character, a constellation and a weapon, then press **Add**. Filter characters by element using the element input."
        elif self.weapon is None:
            intro = (
                f"{label} {self.bot.icons.mention(self.character.emoji_name)}{self.character.display_name}"
                f" · C{self.constellation}\nNow pick a weapon."
            )
        else:
            preview = calculate(
                self._build(self.character, self.constellation, self.weapon), self.bot.rules, exceptions
            )
            action = "Press **Add** to put it on the team." if self.editing is None else "Press **Save** to update it."
            intro = (
                f"{label} {self.bot.icons.mention(self.character.emoji_name)}{self.character.display_name}"
                f" · C{self.constellation} · {self.bot.icons.mention(self.weapon.emoji_name)}{self.weapon.name}"
                f" → **{fmt(preview.total)}** cost\n{action}"
            )

        rules = self.bot.rules
        embed = breakdown_embed(
            "Team cost — manual input",
            results,
            self.bot.icons,
            intro=intro,
            footer=(
                f"Limited 5★: {fmt(rules.limited.base)} + {fmt(rules.limited.per_constellation)} per constellation"
                f" · Signature weapon: {fmt(rules.weapon_costs[WeaponTier.SIGNATURE])}"
                f" · Other limited 5★ weapon: {fmt(rules.weapon_costs[WeaponTier.LIMITED_FIVE_STAR])}"
            ),
        )
        if self.character is not None:
            embed.set_thumbnail(url=self.character.icon_url)
        return embed

    def rebuild(self) -> None:
        self._exceptions = self.bot.exceptions.exception_set(self.guild_id)
        self.clear_items()
        self.add_item(TeamSelect(self) if self.picking else ElementSelect(self))
        self.add_item(CharacterSelect(self))
        self.add_item(ConstellationSelect(self))
        self.add_item(WeaponSelect(self))

        saving = self.editing is not None
        add = discord.ui.Button(
            label="Save" if saving else "Add", style=discord.ButtonStyle.success, emoji="💾" if saving else "➕", row=4
        )
        add.disabled = self.character is None or self.weapon is None
        add.callback = self.on_add
        edit = discord.ui.Button(
            label="Cancel" if self.in_edit_mode else "Edit",
            style=discord.ButtonStyle.secondary,
            emoji="✖️" if self.in_edit_mode else "✏️",
            row=4,
        )
        edit.disabled = not self.team
        edit.callback = self.on_edit
        undo = discord.ui.Button(label="Undo", style=discord.ButtonStyle.secondary, emoji="↩️", row=4)
        undo.disabled = not self.team or self.in_edit_mode
        undo.callback = self.on_undo
        clear = discord.ui.Button(label="Clear", style=discord.ButtonStyle.danger, emoji="🗑️", row=4)
        clear.disabled = not self.team or self.in_edit_mode
        clear.callback = self.on_clear
        share = discord.ui.Button(label="Share", style=discord.ButtonStyle.primary, emoji="📤", row=4)
        share.disabled = not self.team
        share.callback = self.on_share
        for button in (add, edit, undo, clear, share):
            self.add_item(button)

    async def refresh(self, interaction: discord.Interaction) -> None:
        self.rebuild()
        await interaction.response.edit_message(embed=self.embed(), view=self)
        self._last_interaction = interaction

    # ----- lifecycle ------------------------------------------------------------------------

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message(
            "This builder belongs to someone else. Run `/cost manual` to start your own.", ephemeral=True
        )
        return False

    async def on_timeout(self) -> None:
        for item in self.children:
            if isinstance(item, (discord.ui.Button, discord.ui.Select)):
                item.disabled = True
        embed = self.embed()
        embed.set_footer(
            text=f"This builder closed after {TIMEOUT_SECONDS // 60} minutes without activity. "
            "Run /cost manual to start a new one."
        )
        try:
            if self._last_interaction is not None:
                await self._last_interaction.edit_original_response(embed=embed, view=self)
            elif self.message is not None:
                await self.message.edit(embed=embed, view=self)
        except discord.HTTPException:
            log.info("Could not mark a timed-out builder as closed", exc_info=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item) -> None:
        log.exception("Error in manual cost view", exc_info=error)
        message = "Something went wrong updating the builder. Please try again."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)

    # ----- buttons --------------------------------------------------------------------------

    async def on_add(self, interaction: discord.Interaction) -> None:
        if self.character is None or self.weapon is None:
            await interaction.response.send_message("Pick a character and a weapon first.", ephemeral=True)
            return
        if self.editing is None and len(self.team) >= MAX_TEAM:
            await interaction.response.send_message(f"A team can have at most {MAX_TEAM} characters.", ephemeral=True)
            return
        if any(norm(b.character) == norm(self.character.name) for i, b in enumerate(self.team) if i != self.editing):
            await interaction.response.send_message(
                f"{self.character.display_name} is already on the team. Use **Edit** to change it.", ephemeral=True
            )
            return

        build = self._build(self.character, self.constellation, self.weapon)
        if self.editing is None:
            self.team.append(build)
        else:
            self.team[self.editing] = build
            self.editing = None
        self._clear_selection()
        await self.refresh(interaction)

    async def on_edit(self, interaction: discord.Interaction) -> None:
        if self.in_edit_mode:
            self.picking = False
            self.editing = None
        else:
            self.picking = True
        self._clear_selection()
        await self.refresh(interaction)

    async def on_undo(self, interaction: discord.Interaction) -> None:
        if self.team:
            self.team.pop()
        await self.refresh(interaction)

    async def on_clear(self, interaction: discord.Interaction) -> None:
        self.team.clear()
        await self.refresh(interaction)

    async def on_share(self, interaction: discord.Interaction) -> None:
        results = [calculate(b, self.bot.rules, self._exceptions) for b in self.team]
        embed = breakdown_embed(
            f"{interaction.user.display_name}'s team cost", results, self.bot.icons
        )
        await interaction.response.send_message(embed=embed)


class ElementSelect(discord.ui.Select["ManualCostView"]):
    def __init__(self, view: ManualCostView) -> None:
        present = {c.element for c in view.bot.gamedata.characters}
        options = [discord.SelectOption(label="All elements", value=ALL_ELEMENTS, default=view.element is None)]
        options += [
            discord.SelectOption(
                label=label,
                value=value,
                emoji=view.bot.icons.get(element_emoji_name(value)) or fallback,
                default=view.element == value,
            )
            for value, (label, fallback) in ELEMENTS.items()
            if value in present
        ]
        super().__init__(placeholder="Filter by element", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view = self.view
        assert view is not None
        value = self.values[0]
        view.element = None if value == ALL_ELEMENTS else value
        view.char_page = 0
        await view.refresh(interaction)


class TeamSelect(discord.ui.Select["ManualCostView"]):
    """Takes the element filter's place after pressing Edit: which team member to change."""

    def __init__(self, view: ManualCostView) -> None:
        gamedata = view.bot.gamedata
        options = []
        for i, b in enumerate(view.team):
            character = gamedata.character(b.character_id) if b.character_id else None
            options.append(
                discord.SelectOption(
                    label=f"{i + 1}. {character.display_name if character else b.character}"[:100],
                    value=str(i),
                    description=f"C{b.constellation} · {b.weapon}"[:100],
                    emoji=view.bot.icons.get(character.emoji_name) if character else None,
                )
            )
        super().__init__(placeholder="Choose a team member to edit", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view = self.view
        assert view is not None
        if not view.start_editing(int(self.values[0])):
            await interaction.response.send_message("Couldn't load that team member. Try another one.", ephemeral=True)
            return
        await view.refresh(interaction)


class CharacterSelect(discord.ui.Select["ManualCostView"]):
    def __init__(self, view: ManualCostView) -> None:
        rules = view.bot.rules
        options = []
        for c in view.characters():
            tier = rules.character_tier(c.name, c.rarity)
            element = ELEMENTS.get(c.element, (c.element,))[0]
            options.append(
                discord.SelectOption(
                    label=c.display_name,
                    value=c.id,
                    description=f"{tier} · {element} · {WEAPON_TYPES.get(c.weapon_type, c.weapon_type)}",
                    emoji=view.bot.icons.get(c.emoji_name),
                    default=view.character is not None and view.character.id == c.id,
                )
            )
        if not options:
            # Everyone matching the element filter is already on the team.
            super().__init__(
                placeholder="Everyone here is already on the team",
                options=[discord.SelectOption(label="-", value=NO_OPTION)],
                row=1,
                disabled=True,
            )
            return
        shown, view.char_page, pages = _page_options(options, view.char_page)
        placeholder = "Choose a character" + (f" (page {view.char_page + 1}/{pages})" if pages > 1 else "")
        super().__init__(placeholder=placeholder, options=shown, row=1, disabled=view.picking)

    async def callback(self, interaction: discord.Interaction) -> None:
        view = self.view
        assert view is not None
        value = self.values[0]
        if value == PREV_PAGE:
            view.char_page -= 1
        elif value == NEXT_PAGE:
            view.char_page += 1
        else:
            character = view.bot.gamedata.character(value)
            if character is not None and (view.character is None or character.id != view.character.id):
                view.character = character
                view.constellation = 0
                view.weapon = None
                view.weapon_page = 0
        await view.refresh(interaction)


class ConstellationSelect(discord.ui.Select["ManualCostView"]):
    def __init__(self, view: ManualCostView) -> None:
        exceptions = view._exceptions
        character = view.character
        icons = view.bot.icons
        options = []
        for n in range(7):
            label = f"C{n}"
            description = "No constellations" if n == 0 else f"Constellations 1–{n}"
            emoji: discord.Emoji | str | None = KEYCAPS[n]
            if character is not None:
                costs = constellation_costs(character.name, character.rarity, n, view.bot.rules, exceptions)
                description = f"Constellation cost: {fmt(sum(c.cost for c in costs))}"
                if any(c.exception for c in costs):
                    description += " (includes exceptions)"
                if n == 0:
                    emoji = icons.get(character.emoji_name) or emoji
                elif n <= len(character.constellations):
                    label = f"C{n} · {character.constellations[n - 1].name}"[:100]
                    emoji = icons.get(character.constellation_emoji_name(n)) or emoji
            options.append(
                discord.SelectOption(
                    label=label,
                    value=str(n),
                    description=description,
                    emoji=emoji,
                    default=character is not None and view.constellation == n,
                )
            )
        super().__init__(
            placeholder="Choose a constellation level" if view.character else "Pick a character first",
            options=options,
            row=2,
            disabled=view.character is None,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view = self.view
        assert view is not None
        view.constellation = int(self.values[0])
        await view.refresh(interaction)


class WeaponSelect(discord.ui.Select["ManualCostView"]):
    def __init__(self, view: ManualCostView) -> None:
        character = view.character
        if character is None:
            super().__init__(
                placeholder="Pick a character first",
                options=[discord.SelectOption(label="-", value=NO_OPTION)],
                row=3,
                disabled=True,
            )
            return

        exceptions = view._exceptions
        options = []
        for w in view.weapons():
            tier, cost = weapon_cost(character.name, w.name, w.rarity, view.bot.rules, exceptions)
            description = f"{tier} · Weapon cost: {fmt(cost.cost)}"
            if cost.exception is not None:
                description += " (exception)"
            options.append(
                discord.SelectOption(
                    label=w.name[:100],
                    value=str(w.id),
                    description=f"{w.rarity}★ · {description}"[:100],
                    emoji=view.bot.icons.get(w.emoji_name),
                    default=view.weapon is not None and view.weapon.id == w.id,
                )
            )
        shown, view.weapon_page, pages = _page_options(options, view.weapon_page)
        weapon_type = WEAPON_TYPES.get(character.weapon_type, "weapon")
        placeholder = f"Choose a {weapon_type.lower()}" + (f" (page {view.weapon_page + 1}/{pages})" if pages > 1 else "")
        super().__init__(placeholder=placeholder, options=shown, row=3)

    async def callback(self, interaction: discord.Interaction) -> None:
        view = self.view
        assert view is not None
        value = self.values[0]
        if value == PREV_PAGE:
            view.weapon_page -= 1
        elif value == NEXT_PAGE:
            view.weapon_page += 1
        else:
            view.weapon = view.bot.gamedata.weapon(int(value))
        await view.refresh(interaction)
