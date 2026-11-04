"""Runtime settings, read from environment variables (and a local .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT_DIR / "data"


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _int_set(value: str | None) -> frozenset[int]:
    if not value:
        return frozenset()
    return frozenset(int(part) for part in value.replace(" ", "").split(",") if part)


@dataclass(frozen=True, slots=True)
class Settings:
    discord_token: str
    redis_url: str | None
    owner_ids: frozenset[int] = field(default_factory=frozenset)
    dev_guild_id: int | None = None
    owner_guild_id: int | None = None
    sync_emojis: bool = True
    include_beta: bool = False
    enka_user_agent: str = "StygianCostCalc/1.0"
    rules_path: Path = DATA_DIR / "rules.json"
    exceptions_path: Path = DATA_DIR / "exceptions.json"
    editors_path: Path = DATA_DIR / "editors.json"
    uids_path: Path = DATA_DIR / "discordUID.json"


def load_settings() -> Settings:
    load_dotenv(ROOT_DIR / ".env")

    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token:
        raise RuntimeError("DISCORD_TOKEN is not set (see .env.example)")

    dev_guild = os.getenv("DEV_GUILD_ID", "").strip()
    owner_guild = os.getenv("OWNER_GUILD_ID", "").strip()
    # Files the bot writes at runtime; defaults to data/ next to rules.json.
    state_dir = Path(os.getenv("STATE_DIR", "").strip() or DATA_DIR)
    return Settings(
        discord_token=token,
        redis_url=os.getenv("REDIS_URL", "redis://localhost:6379/0").strip() or None,
        owner_ids=_int_set(os.getenv("OWNER_IDS")),
        dev_guild_id=int(dev_guild) if dev_guild else None,
        owner_guild_id=int(owner_guild) if owner_guild else None,
        sync_emojis=_bool(os.getenv("SYNC_EMOJIS"), True),
        include_beta=_bool(os.getenv("INCLUDE_BETA"), False),
        enka_user_agent=os.getenv("ENKA_USER_AGENT", "StygianCostCalc/1.0").strip(),
        exceptions_path=state_dir / "exceptions.json",
        editors_path=state_dir / "editors.json",
        uids_path=state_dir / "discordUID.json",
    )
