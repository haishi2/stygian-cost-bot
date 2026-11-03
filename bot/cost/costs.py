"""Pure cost calculation: no Discord, network or file access.

Formula (per character):
    base (by tier) + per-constellation cost for each constellation + weapon cost

Tiers come from rules.json. Exceptions replace a single component:
    - "base":          replaces the character's base cost
    - "constellation": replaces the cost of one specific constellation (e.g. Ayato C3 -> 0)
    - "weapon":        replaces the weapon cost, for one character or for anyone holding it

When several exceptions match, character-specific beats generic, then guild beats global.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

ExceptionType = Literal["base", "constellation", "weapon"]


def norm(name: str) -> str:
    """Normalise a name for comparison: case-insensitive, ignores spaces and punctuation."""
    return re.sub(r"[^0-9a-z]", "", name.casefold())


def fmt(value: float) -> str:
    return f"{value:g}"


class CharacterTier(StrEnum):
    LIMITED_FIVE_STAR = "Limited 5★"
    STANDARD_FIVE_STAR = "Standard 5★"
    FOUR_STAR = "4★"


class WeaponTier(StrEnum):
    SIGNATURE = "Signature 5★"
    LIMITED_FIVE_STAR = "Limited 5★"
    STANDARD_FIVE_STAR = "Standard 5★"
    BELOW_FIVE_STAR = "Non-5★"


@dataclass(frozen=True, slots=True)
class TierCost:
    base: float
    per_constellation: float


@dataclass(frozen=True, slots=True)
class CostRules:
    limited: TierCost
    standard: TierCost
    four_star: TierCost
    weapon_costs: dict[WeaponTier, float]
    standard_characters: frozenset[str]
    standard_weapons: frozenset[str]
    signatures: dict[str, frozenset[str]]
    aliases: dict[str, str]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CostRules:
        costs = data["costs"]
        weapon = costs["weapon"]

        def tier(key: str) -> TierCost:
            return TierCost(float(costs[key]["base"]), float(costs[key]["per_constellation"]))

        return cls(
            limited=tier("limited_five_star"),
            standard=tier("standard_five_star"),
            four_star=tier("four_star"),
            weapon_costs={
                WeaponTier.SIGNATURE: float(weapon["signature"]),
                WeaponTier.LIMITED_FIVE_STAR: float(weapon["limited_five_star"]),
                WeaponTier.STANDARD_FIVE_STAR: float(weapon["standard_five_star"]),
                WeaponTier.BELOW_FIVE_STAR: float(weapon["below_five_star"]),
            },
            standard_characters=frozenset(norm(n) for n in data.get("standard_characters", [])),
            standard_weapons=frozenset(norm(n) for n in data.get("standard_weapons", [])),
            signatures={
                norm(char): frozenset(norm(w) for w in weapons)
                for char, weapons in data.get("signature_weapons", {}).items()
            },
            aliases={norm(k): v for k, v in data.get("aliases", {}).items()},
        )

    def character_tier(self, name: str, rarity: int) -> CharacterTier:
        if rarity < 5:
            return CharacterTier.FOUR_STAR
        if norm(name) in self.standard_characters:
            return CharacterTier.STANDARD_FIVE_STAR
        return CharacterTier.LIMITED_FIVE_STAR

    def tier_cost(self, tier: CharacterTier) -> TierCost:
        return {
            CharacterTier.LIMITED_FIVE_STAR: self.limited,
            CharacterTier.STANDARD_FIVE_STAR: self.standard,
            CharacterTier.FOUR_STAR: self.four_star,
        }[tier]

    def weapon_tier(self, character: str, weapon: str, rarity: int) -> WeaponTier:
        if rarity < 5:
            return WeaponTier.BELOW_FIVE_STAR
        if norm(weapon) in self.standard_weapons:
            return WeaponTier.STANDARD_FIVE_STAR
        if norm(weapon) in self.signatures.get(norm(character), frozenset()):
            return WeaponTier.SIGNATURE
        return WeaponTier.LIMITED_FIVE_STAR

    def is_signature(self, character: str, weapon: str) -> bool:
        return norm(weapon) in self.signatures.get(norm(character), frozenset())


@dataclass(frozen=True, slots=True)
class CostException:
    id: str
    type: ExceptionType
    cost: float
    character: str | None = None
    constellation: int | None = None
    weapon: str | None = None
    note: str = ""
    scope: Literal["global", "guild"] = "global"
    added_by: int | None = None
    added_at: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any], scope: Literal["global", "guild"]) -> CostException:
        return cls(
            id=str(data["id"]),
            type=data["type"],
            cost=float(data["cost"]),
            character=data.get("character"),
            constellation=data.get("constellation"),
            weapon=data.get("weapon"),
            note=data.get("note") or "",
            scope=scope,
            added_by=data.get("added_by"),
            added_at=data.get("added_at"),
        )

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"id": self.id, "type": self.type}
        if self.character is not None:
            data["character"] = self.character
        if self.constellation is not None:
            data["constellation"] = self.constellation
        if self.weapon is not None:
            data["weapon"] = self.weapon
        data |= {
            "cost": self.cost,
            "note": self.note,
            "added_by": self.added_by,
            "added_at": self.added_at,
        }
        return data

    @property
    def key(self) -> tuple[str, str, int | None, str]:
        """Identity used for de-duplication: one exception per key per scope."""
        return (self.type, norm(self.character or ""), self.constellation, norm(self.weapon or ""))

    def describe(self) -> str:
        match self.type:
            case "base":
                target = f"{self.character} base"
            case "constellation":
                target = f"{self.character} C{self.constellation}"
            case _:
                target = f"{self.weapon}" + (f" on {self.character}" if self.character else "")
        return f"{target} → {fmt(self.cost)}"


class ExceptionSet:
    """Fast lookup over the exceptions that apply in one context (global + one guild)."""

    def __init__(self, exceptions: list[CostException]) -> None:
        # Guild entries come last so they overwrite global ones with the same key.
        ordered = sorted(exceptions, key=lambda e: e.scope == "guild")
        self._base: dict[str, CostException] = {}
        self._const: dict[tuple[str, int], CostException] = {}
        self._weapon: dict[tuple[str, str], CostException] = {}
        for exc in ordered:
            char = norm(exc.character or "")
            match exc.type:
                case "base":
                    self._base[char] = exc
                case "constellation" if exc.constellation is not None:
                    self._const[(char, exc.constellation)] = exc
                case "weapon":
                    self._weapon[(char, norm(exc.weapon or ""))] = exc

    def base(self, character: str) -> CostException | None:
        return self._base.get(norm(character))

    def constellation(self, character: str, n: int) -> CostException | None:
        return self._const.get((norm(character), n))

    def weapon(self, character: str, weapon: str) -> CostException | None:
        w = norm(weapon)
        return self._weapon.get((norm(character), w)) or self._weapon.get(("", w))


@dataclass(frozen=True, slots=True)
class BuildInput:
    character: str
    rarity: int
    constellation: int
    weapon: str
    weapon_rarity: int
    refinement: int | None = None
    character_id: str | None = None
    weapon_id: int | None = None


@dataclass(frozen=True, slots=True)
class ComponentCost:
    label: str
    default: float
    exception: CostException | None = None

    @property
    def cost(self) -> float:
        return self.exception.cost if self.exception is not None else self.default


@dataclass(frozen=True, slots=True)
class CharacterCost:
    build: BuildInput
    tier: CharacterTier
    weapon_tier: WeaponTier
    base: ComponentCost
    weapon: ComponentCost
    constellations: list[ComponentCost] = field(default_factory=list)

    @property
    def constellation_total(self) -> float:
        return sum(c.cost for c in self.constellations)

    @property
    def total(self) -> float:
        return self.base.cost + self.constellation_total + self.weapon.cost

    @property
    def exceptions(self) -> list[CostException]:
        components = [self.base, *self.constellations, self.weapon]
        return [c.exception for c in components if c.exception is not None]


def constellation_costs(
    character: str, rarity: int, constellation: int, rules: CostRules, exceptions: ExceptionSet
) -> list[ComponentCost]:
    per_constellation = rules.tier_cost(rules.character_tier(character, rarity)).per_constellation
    return [
        ComponentCost(f"C{n}", per_constellation, exceptions.constellation(character, n))
        for n in range(1, max(0, min(constellation, 6)) + 1)
    ]


def weapon_cost(
    character: str, weapon: str, rarity: int, rules: CostRules, exceptions: ExceptionSet
) -> tuple[WeaponTier, ComponentCost]:
    tier = rules.weapon_tier(character, weapon, rarity)
    return tier, ComponentCost(f"Weapon ({tier})", rules.weapon_costs[tier], exceptions.weapon(character, weapon))


def calculate(build: BuildInput, rules: CostRules, exceptions: ExceptionSet) -> CharacterCost:
    tier = rules.character_tier(build.character, build.rarity)
    base = ComponentCost(f"Base ({tier})", rules.tier_cost(tier).base, exceptions.base(build.character))
    weapon_tier, weapon = weapon_cost(build.character, build.weapon, build.weapon_rarity, rules, exceptions)
    return CharacterCost(
        build=build,
        tier=tier,
        weapon_tier=weapon_tier,
        base=base,
        weapon=weapon,
        constellations=constellation_costs(build.character, build.rarity, build.constellation, rules, exceptions),
    )


def calculate_team(
    builds: list[BuildInput], rules: CostRules, exceptions: ExceptionSet
) -> list[CharacterCost]:
    return [calculate(b, rules, exceptions) for b in builds]
