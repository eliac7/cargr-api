"""Small async TTL cache with optional stale-on-error behaviour."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)


class AsyncTTLCache:
    def __init__(self, maxsize: int = 512, clock: Callable[[], float] | None = None):
        self._maxsize = max(1, maxsize)
        self._clock = clock or time.monotonic
        self._entries: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._lock = asyncio.Lock()

    async def get_or_fetch(
        self,
        key: str,
        ttl_s: float,
        fetcher: Callable[[], Awaitable[Any]],
        *,
        force_refresh: bool = False,
        stale_on_error: bool = False,
    ) -> Any:
        now = self._clock()
        if not force_refresh:
            entry = self._entries.get(key)
            if entry is not None and entry[0] > now:
                self._entries.move_to_end(key)
                return entry[1]

        async with self._lock:
            now = self._clock()
            entry = self._entries.get(key)
            if not force_refresh and entry is not None and entry[0] > now:
                self._entries.move_to_end(key)
                return entry[1]

            try:
                value = await fetcher()
            except Exception:
                if stale_on_error and entry is not None:
                    logger.warning("Upstream fetch failed for %s; returning stale cached value", key)
                    self._entries.move_to_end(key)
                    return entry[1]
                raise

            self._entries[key] = (self._clock() + ttl_s, value)
            self._entries.move_to_end(key)
            self._evict(now)
            return value

    def _evict(self, now: float) -> None:
        # Drop expired entries first, then oldest entries over capacity.
        for key in [k for k, (expires_at, _) in self._entries.items() if expires_at <= now]:
            self._entries.pop(key, None)
        while len(self._entries) > self._maxsize:
            self._entries.popitem(last=False)

    async def invalidate_prefix(self, prefix: str) -> None:
        async with self._lock:
            for key in [k for k in self._entries if k.startswith(prefix)]:
                self._entries.pop(key, None)

    async def clear(self) -> None:
        async with self._lock:
            self._entries.clear()

    async def preload(self, key: str, ttl_s: float, value: Any) -> None:
        async with self._lock:
            self._entries[key] = (self._clock() + ttl_s, value)
            self._entries.move_to_end(key)
            self._evict(self._clock())
