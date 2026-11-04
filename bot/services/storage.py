"""JSON-file persistence for cost rules, exceptions, per-guild editors and linked UIDs.

Files are small and hand-editable; writes are atomic (temp file + rename) and serialised
with a lock so concurrent commands can't interleave.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import os
import secrets
import shutil
import tempfile
from pathlib import Path
from typing import Any, Literal

from ..cost.costs import CostException, CostRules, ExceptionSet


def _read_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return default
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def seed_file(path: Path, seed: Path) -> None:
    """Copy `seed` to `path` if `path` doesn't exist yet (first start with a separate state dir)."""
    if not path.exists() and seed.exists() and path.resolve() != seed.resolve():
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(seed, path)


def load_rules(path: Path) -> CostRules:
    return CostRules.from_dict(_read_json(path, {}))


class ExceptionStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = asyncio.Lock()
        self._global: list[CostException] = []
        self._guilds: dict[int, list[CostException]] = {}
        self.reload()

    def reload(self) -> None:
        data = _read_json(self.path, {"global": [], "guilds": {}})
        # Parse everything before assigning, so a bad file leaves the current data in place.
        global_ = [CostException.from_dict(e, "global") for e in data.get("global", [])]
        guilds = {
            int(gid): [CostException.from_dict(e, "guild") for e in entries]
            for gid, entries in data.get("guilds", {}).items()
        }
        self._global, self._guilds = global_, guilds

    def _save(self) -> None:
        _write_json(
            self.path,
            {
                "global": [e.to_dict() for e in self._global],
                "guilds": {
                    str(gid): [e.to_dict() for e in entries]
                    for gid, entries in self._guilds.items()
                    if entries
                },
            },
        )

    def applicable(self, guild_id: int | None) -> list[CostException]:
        return [*self._global, *self._guilds.get(guild_id or 0, [])]

    def exception_set(self, guild_id: int | None) -> ExceptionSet:
        return ExceptionSet(self.applicable(guild_id))

    async def upsert(
        self,
        *,
        scope: Literal["global", "guild"],
        guild_id: int | None,
        type: Literal["base", "constellation", "weapon"],
        cost: float,
        character: str | None = None,
        constellation: int | None = None,
        weapon: str | None = None,
        note: str = "",
        added_by: int | None = None,
    ) -> tuple[CostException, CostException | None]:
        """Add an exception, replacing any existing one for the same target in the same scope.

        Returns (new_exception, replaced_exception_or_None).
        """
        new = CostException(
            id=secrets.token_hex(3),
            type=type,
            cost=cost,
            character=character,
            constellation=constellation,
            weapon=weapon,
            note=note,
            scope=scope,
            added_by=added_by,
            added_at=datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
        )
        async with self._lock:
            bucket = self._bucket(scope, guild_id)
            replaced = next((e for e in bucket if e.key == new.key), None)
            if replaced is not None:
                bucket.remove(replaced)
            bucket.append(new)
            self._save()
        return new, replaced

    async def remove(
        self, exception_id: str, *, scope: Literal["global", "guild"], guild_id: int | None
    ) -> CostException | None:
        """Remove by id from one scope (global, or this guild's). Returns the removed entry."""
        async with self._lock:
            bucket = self._global if scope == "global" else self._guilds.get(guild_id or 0, [])
            for exc in bucket:
                if exc.id == exception_id:
                    bucket.remove(exc)
                    self._save()
                    return exc
        return None

    def scoped(self, scope: Literal["global", "guild"], guild_id: int | None) -> list[CostException]:
        """Only the global exceptions, or only this guild's own."""
        return list(self._global if scope == "global" else self._guilds.get(guild_id or 0, []))

    def _bucket(self, scope: str, guild_id: int | None) -> list[CostException]:
        if scope == "global":
            return self._global
        if guild_id is None:
            raise ValueError("Guild-scoped exceptions need a guild id")
        return self._guilds.setdefault(guild_id, [])


class EditorStore:
    """Users that a server's admins have allowed to manage cost exceptions."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = asyncio.Lock()
        self._editors: dict[int, set[int]] = {}
        self.reload()

    def reload(self) -> None:
        data = _read_json(self.path, {"guilds": {}})
        self._editors = {int(gid): {int(u) for u in users} for gid, users in data.get("guilds", {}).items()}

    def _save(self) -> None:
        _write_json(
            self.path,
            {"guilds": {str(gid): sorted(users) for gid, users in self._editors.items() if users}},
        )

    def is_editor(self, guild_id: int, user_id: int) -> bool:
        return user_id in self._editors.get(guild_id, set())

    def editors(self, guild_id: int) -> list[int]:
        return sorted(self._editors.get(guild_id, set()))

    async def add(self, guild_id: int, user_id: int) -> bool:
        async with self._lock:
            users = self._editors.setdefault(guild_id, set())
            if user_id in users:
                return False
            users.add(user_id)
            self._save()
            return True

    async def remove(self, guild_id: int, user_id: int) -> bool:
        async with self._lock:
            users = self._editors.get(guild_id, set())
            if user_id not in users:
                return False
            users.discard(user_id)
            self._save()
            return True


class UIDStore:
    """Genshin UIDs that users have linked to their Discord account (one per user)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = asyncio.Lock()
        self._uids: dict[int, int] = {}
        self.reload()

    def reload(self) -> None:
        data = _read_json(self.path, {"users": {}})
        self._uids = {int(user_id): int(uid) for user_id, uid in data.get("users", {}).items()}

    def _save(self) -> None:
        _write_json(self.path, {"users": {str(user_id): uid for user_id, uid in sorted(self._uids.items())}})

    def get(self, user_id: int) -> int | None:
        return self._uids.get(user_id)

    async def set(self, user_id: int, uid: int) -> int | None:
        """Link `uid` to the user, replacing any earlier one. Returns the previous UID."""
        async with self._lock:
            previous = self._uids.get(user_id)
            if previous != uid:
                self._uids[user_id] = uid
                self._save()
            return previous

    async def remove(self, user_id: int) -> int | None:
        """Unlink the user's UID. Returns the removed UID, or None if they had none."""
        async with self._lock:
            uid = self._uids.pop(user_id, None)
            if uid is not None:
                self._save()
            return uid