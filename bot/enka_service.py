"""Enka.Network showcase lookups with a Redis cache.

Raw responses are cached under `stygiancost:enka:gi:<uid>` for the `ttl` Enka returns with
each response (the time until Enka will serve fresh data anyway). If Redis is unavailable the
bot keeps working, just without the cache.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

import enka
import orjson
import pydantic
import redis.asyncio as redis
from enka.errors import (
    AlgoScrewedUpMassivelyError,
    APIRequestTimeoutError,
    EnkaAPIError,
    GameMaintenanceError,
    GatewayTimeoutError,
    GeneralServerError,
    PlayerDoesNotExistError,
    RateLimitedError,
    WrongUIDFormatError,
)

log = logging.getLogger(__name__)

UID_PATTERN = re.compile(r"^\d{9,10}$")
CACHE_PREFIX = "stygiancost:enka:gi:"
DEFAULT_TTL = 60
MIN_TTL = 30


class ShowcaseError(Exception):
    """A failure we can explain to the user."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.retryable = retryable


def describe_enka_error(error: Exception) -> ShowcaseError:
    match error:
        case WrongUIDFormatError():
            return ShowcaseError("That UID isn't valid. Genshin UIDs are 9 or 10 digits.")
        case PlayerDoesNotExistError():
            return ShowcaseError("No player exists with that UID. Double-check it and the server region.")
        case GameMaintenanceError():
            return ShowcaseError("Genshin Impact is under maintenance, so Enka can't fetch profiles right now.", retryable=True)
        case RateLimitedError():
            return ShowcaseError("Enka.Network is rate-limiting us. Try again in a minute.", retryable=True)
        case GeneralServerError() | AlgoScrewedUpMassivelyError():
            return ShowcaseError("Enka.Network had a server error. Try again shortly.", retryable=True)
        case GatewayTimeoutError() | APIRequestTimeoutError():
            return ShowcaseError("Enka.Network took too long to respond. Try again shortly.", retryable=True)
        case EnkaAPIError():
            return ShowcaseError("Enka.Network returned an unexpected error. Try again later.", retryable=True)
        case _:
            return ShowcaseError("Something went wrong while reading this profile.")


class EnkaService:
    def __init__(self, *, user_agent: str, redis_url: str | None) -> None:
        self._client = enka.GenshinClient(
            enka.gi.Language.ENGLISH, headers={"User-Agent": user_agent}
        )
        self._redis = redis.from_url(redis_url) if redis_url else None
        self._redis_ok = False
        self._started = False
        self._locks: dict[str, asyncio.Lock] = {}

    async def start(self) -> None:
        await self._client.start()
        self._started = True
        try:
            # Pull the latest name/icon text maps once per start-up so new characters resolve.
            await self._client.update_assets()
        except Exception:
            log.warning("Could not update Enka assets; continuing with bundled ones", exc_info=True)

        if self._redis is not None:
            try:
                await self._redis.ping()
                self._redis_ok = True
                log.info("Connected to Redis")
            except (redis.RedisError, OSError) as e:
                log.warning("Redis is unreachable (%s); Enka responses will not be cached", e)

    async def close(self) -> None:
        # Safe to call before start() (e.g. a bad token fails at login) and more than once
        # (a stop signal closes the bot, then leaving `async with bot` closes it again).
        if self._started:
            self._started = False
            await self._client.close()
        if self._redis is not None:
            self._redis_ok = False
            client, self._redis = self._redis, None
            await client.aclose()

    async def fetch_showcase(self, uid: str) -> tuple[enka.gi.ShowcaseResponse, bool]:
        """Fetch a profile. Returns (showcase, served_from_cache).

        Raises ShowcaseError with a user-facing message on any failure.
        """
        uid = uid.strip()
        if not UID_PATTERN.match(uid):
            raise ShowcaseError("That UID isn't valid. Genshin UIDs are 9 or 10 digits.")

        # Collapse concurrent lookups of the same UID into one request.
        lock = self._locks.setdefault(uid, asyncio.Lock())
        try:
            async with lock:
                raw = await self._cache_get(uid)
                cached = raw is not None
                if raw is None:
                    try:
                        raw = await self._client.fetch_showcase(uid, raw=True)
                    except Exception as e:
                        log.info("Enka lookup for %s failed: %r", uid, e)
                        raise describe_enka_error(e) from e
                    await self._cache_set(uid, raw)
        finally:
            if not lock.locked():
                self._locks.pop(uid, None)

        try:
            return self._client.parse_showcase(raw), cached
        except (pydantic.ValidationError, KeyError, ValueError) as e:
            log.exception("Could not parse Enka response for %s", uid)
            await self._cache_delete(uid)
            raise ShowcaseError("Enka returned data this bot couldn't read. Try again later.") from e

    async def _cache_get(self, uid: str) -> dict[str, Any] | None:
        if not self._redis_ok:
            return None
        try:
            value = await self._redis.get(CACHE_PREFIX + uid)  # type: ignore[union-attr]
        except redis.RedisError:
            log.warning("Redis read failed", exc_info=True)
            return None
        return orjson.loads(value) if value else None

    async def _cache_set(self, uid: str, data: dict[str, Any]) -> None:
        if not self._redis_ok:
            return
        ttl = max(int(data.get("ttl") or DEFAULT_TTL), MIN_TTL)
        try:
            await self._redis.set(CACHE_PREFIX + uid, orjson.dumps(data), ex=ttl)  # type: ignore[union-attr]
        except redis.RedisError:
            log.warning("Redis write failed", exc_info=True)

    async def _cache_delete(self, uid: str) -> None:
        if not self._redis_ok:
            return
        try:
            await self._redis.delete(CACHE_PREFIX + uid)  # type: ignore[union-attr]
        except redis.RedisError:
            log.warning("Redis delete failed", exc_info=True)

    async def ttl_remaining(self, uid: str) -> int | None:
        if not self._redis_ok:
            return None
        try:
            ttl = await self._redis.ttl(CACHE_PREFIX + uid)  # type: ignore[union-attr]
        except redis.RedisError:
            return None
        return ttl if ttl and ttl > 0 else None
