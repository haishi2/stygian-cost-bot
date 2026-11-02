"""Renders cost breakdowns as Discord embeds."""

from __future__ import annotations

import discord

from .costs import CharacterCost, ComponentCost, fmt
from .emojis import EmojiRegistry, character_emoji_name, constellation_emoji_name, weapon_emoji_name

COLOR = discord.Color.from_rgb(118, 92, 196)
ERROR_COLOR = discord.Color.red()
MAX_FIELDS = 25


def _component_line(component: ComponentCost) -> str:
    if component.exception is None:
        return f"{component.label}: **{fmt(component.cost)}**"
    return f"{component.label}: **{fmt(component.cost)}** ~~{fmt(component.default)}~~"


def character_field(result: CharacterCost, emojis: EmojiRegistry, index: int) -> tuple[str, str]:
    b = result.build
    char_emoji = emojis.mention(character_emoji_name(b.character_id)) if b.character_id else ""
    weapon_emoji = emojis.mention(weapon_emoji_name(b.weapon_id)) if b.weapon_id else ""

    name = f"{index}. {b.character} — {fmt(result.total)} cost"

    weapon_text = b.weapon
    if b.refinement:
        weapon_text += f" (R{b.refinement})"
    lines = [f"{char_emoji}**C{b.constellation}** · {weapon_emoji}{weapon_text}", _component_line(result.base)]

    if result.constellations:
        default_total = sum(c.default for c in result.constellations)
        n = len(result.constellations)
        icons = (
            "".join(emojis.mention(constellation_emoji_name(b.character_id, i)).strip() for i in range(1, n + 1))
            if b.character_id
            else ""
        )
        label = "C1" if n == 1 else f"C1–C{n}"
        con_line = f"Constellations ({label}) {icons}: **{fmt(result.constellation_total)}**".replace(" :", ":")
        if result.constellation_total != default_total:
            con_line += f" ~~{fmt(default_total)}~~"
        lines.append(con_line)
    else:
        lines.append("Constellations: **0**")

    lines.append(_component_line(result.weapon))

    for exc in result.exceptions:
        note = f" — {exc.note}" if exc.note else ""
        scope = "server" if exc.scope == "guild" else "global"
        lines.append(f"📌 Exception `{exc.id}` ({scope}): {exc.describe()}{note}")

    value = "\n".join(lines)
    return name, value[:1024]


def breakdown_embed(
    title: str,
    results: list[CharacterCost],
    emojis: EmojiRegistry,
    *,
    intro: str | None = None,
    warnings: list[str] | None = None,
    footer: str | None = None,
) -> discord.Embed:
    total = sum(r.total for r in results)
    parts = []
    if intro:
        parts.append(intro)
    parts.append(f"## Total cost: {fmt(total)}" if results else "*No characters added yet.*")
    if warnings:
        parts.append("\n".join(f"⚠️ {w}" for w in warnings))

    embed = discord.Embed(title=title, description="\n".join(parts)[:4096], color=COLOR)
    for i, result in enumerate(results[:MAX_FIELDS], start=1):
        name, value = character_field(result, emojis, i)
        embed.add_field(name=name, value=value, inline=False)
    if footer:
        embed.set_footer(text=footer)
    return embed


def error_embed(message: str, *, title: str = "Something went wrong") -> discord.Embed:
    return discord.Embed(title=title, description=message, color=ERROR_COLOR)
