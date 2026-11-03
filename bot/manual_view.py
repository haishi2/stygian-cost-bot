"""Interactive team builder for /cost manual.

Layout (Discord allows five rows):
    1. element filter      2. character      3. constellation      4. weapon
    5. [Add] [Undo] [Clear] [Share]

Select menus hold at most 25 options, so long lists page in place via "previous/next page" options.
"""

from __future__ import annotations

import logging
import math
from typing import TYPE_CHECKING

import discord

from .costs import BuildInput, WeaponTier, calculate, constellation_costs, fmt, norm, weapon_cost
from .embeds import breakdown_embed
from .emojis import element_emoji_name
from .gamedata import ELEMENTS, TRAVELER_IDS, WEAPON_TYPES, CharacterInfo, WeaponInfo

if TYPE_CHECKING:
    from .client import CostBot

log = logging.getLogger(__name__)

PAGE_SIZE = 23  # 25 options minus the two page-navigation entries
PREV_PAGE = "__prev__"
NEXT_PAGE = "__next__"
ALL_ELEMENTS = "__all__"
NO_WEAPON = "__none__"  # placeholder value for the disabled weapon menu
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
        self.rebuild()

    # ----- state helpers -------------------------------------------------------------------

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
        return [
            c
            for c in self.bot.gamedata.characters
            # One Traveler per element is enough; both twins cost the same.
            if (self.element is None or c.element == self.element)
            and not (c.avatar_id in TRAVELER_IDS and c.avatar_id != min(TRAVELER_IDS))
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
        exceptions = self.bot.exceptions.exception_set(self.guild_id)
        results = [calculate(b, self.bot.rules, exceptions) for b in self.team]

        if self.character is None:
            intro = "Pick a character, a constellation and a weapon, then press **Add**. Filter characters by element using the element input."
        elif self.weapon is None:
            intro = (
                f"**Selected:** {self.bot.icons.mention(self.character.emoji_name)}{self.character.display_name}"
                f" · C{self.constellation}\nNow pick a weapon."
            )
        else:
            preview = calculate(
                self._build(self.character, self.constellation, self.weapon), self.bot.rules, exceptions
            )
            intro = (
                f"**Selected:** {self.bot.icons.mention(self.character.emoji_name)}{self.character.display_name}"
                f" · C{self.constellation} · {self.bot.icons.mention(self.weapon.emoji_name)}{self.weapon.name}"
                f" → **{fmt(preview.total)}** cost\nPress **Add** to put it on the team."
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
        self.clear_items()
        self.add_item(ElementSelect(self))
        self.add_item(CharacterSelect(self))
        self.add_item(ConstellationSelect(self))
        self.add_item(WeaponSelect(self))

        add = discord.ui.Button(label="Add", style=discord.ButtonStyle.success, emoji="➕", row=4)
        add.disabled = self.character is None or self.weapon is None
        add.callback = self.on_add
        undo = discord.ui.Button(label="Undo", style=discord.ButtonStyle.secondary, emoji="↩️", row=4)
        undo.disabled = not self.team
        undo.callback = self.on_undo
        clear = discord.ui.Button(label="Clear", style=discord.ButtonStyle.danger, emoji="🗑️", row=4)
        clear.disabled = not self.team
        clear.callback = self.on_clear
        share = discord.ui.Button(label="Share", style=discord.ButtonStyle.primary, emoji="📤", row=4)
        share.disabled = not self.team
        share.callback = self.on_share
        for button in (add, undo, clear, share):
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
        if len(self.team) >= MAX_TEAM:
            await interaction.response.send_message(f"A team can have at most {MAX_TEAM} characters.", ephemeral=True)
            return
        if any(norm(b.character) == norm(self.character.name) for b in self.team):
            await interaction.response.send_message(
                f"{self.character.display_name} is already on the team. Undo or clear to change it.", ephemeral=True
            )
            return

        self.team.append(self._build(self.character, self.constellation, self.weapon))
        self.character = None
        self.constellation = 0
        self.weapon = None
        self.weapon_page = 0
        await self.refresh(interaction)

    async def on_undo(self, interaction: discord.Interaction) -> None:
        if self.team:
            self.team.pop()
        await self.refresh(interaction)

    async def on_clear(self, interaction: discord.Interaction) -> None:
        self.team.clear()
        await self.refresh(interaction)

    async def on_share(self, interaction: discord.Interaction) -> None:
        exceptions = self.bot.exceptions.exception_set(self.guild_id)
        results = [calculate(b, self.bot.rules, exceptions) for b in self.team]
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


class CharacterSelect(discord.ui.Select["ManualCostView"]):
    def __init__(self, view: ManualCostView) -> None:
        rules = view.bot.rules
        options = []
        current_chars_in_team = [char.character for char in view.team]

        for c in view.characters():
            if c.name in current_chars_in_team:
                continue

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
        # The element filter only offers elements that have characters, so this is never empty.
        shown, view.char_page, pages = _page_options(options, view.char_page)
        placeholder = "Choose a character" + (f" (page {view.char_page + 1}/{pages})" if pages > 1 else "")
        super().__init__(placeholder=placeholder, options=shown, row=1)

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
        exceptions = view.bot.exceptions.exception_set(view.guild_id)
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
                options=[discord.SelectOption(label="-", value=NO_WEAPON)],
                row=3,
                disabled=True,
            )
            return

        exceptions = view.bot.exceptions.exception_set(view.guild_id)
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
