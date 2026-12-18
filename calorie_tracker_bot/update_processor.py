"""Different users are handled in parallel; one user's updates stay strictly in order.

Ordering per user matters: e.g. a double-tap on "save meal" must not insert twice.
"""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from typing import Any, Awaitable

from telegram.ext import BaseUpdateProcessor

_MAX_LOCKS = 1000


class PerUserUpdateProcessor(BaseUpdateProcessor):
    def __init__(self, max_concurrent_updates: int = 8) -> None:
        super().__init__(max_concurrent_updates)
        self._locks: OrderedDict[int, asyncio.Lock] = OrderedDict()

    def _lock_for(self, key: int) -> asyncio.Lock:
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
            while len(self._locks) > _MAX_LOCKS:
                oldest_key, oldest = next(iter(self._locks.items()))
                if oldest.locked():
                    break
                self._locks.pop(oldest_key)
        else:
            self._locks.move_to_end(key)
        return lock

    async def do_process_update(self, update: object, coroutine: Awaitable[Any]) -> None:
        user = getattr(update, "effective_user", None)
        if user is None:
            await coroutine
            return
        async with self._lock_for(int(user.id)):
            await coroutine

    async def initialize(self) -> None:
        pass

    async def shutdown(self) -> None:
        pass
