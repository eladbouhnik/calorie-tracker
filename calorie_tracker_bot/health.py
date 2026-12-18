"""Tracks whether Supabase and OpenAI are answering, and alerts the admin on changes.

A dependency is considered *down* after ``failure_threshold`` consecutive failures
(from real calls or from the periodic health check). The admin gets one message when
it goes down and one when it recovers — never a stream of repeats.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Iterable

logger = logging.getLogger(__name__)

SERVICE_LABELS = {"supabase": "Supabase (מסד הנתונים)", "openai": "OpenAI"}


@dataclass
class _ServiceHealth:
    consecutive_failures: int = 0
    down: bool = False
    down_since: float | None = None
    last_error: str = ""


@dataclass
class HealthMonitor:
    failure_threshold: int = 3
    _services: dict[str, _ServiceHealth] = field(default_factory=dict)
    _notify: Callable[[str], Awaitable[None]] | None = None
    _pending: set[asyncio.Task] = field(default_factory=set)

    def set_notifier(self, notify: Callable[[str], Awaitable[None]]) -> None:
        self._notify = notify

    def is_down(self, service: str) -> bool:
        return self._services.get(service, _ServiceHealth()).down

    def record_success(self, service: str) -> None:
        state = self._services.setdefault(service, _ServiceHealth())
        state.consecutive_failures = 0
        if state.down:
            state.down = False
            minutes = int((time.time() - (state.down_since or time.time())) // 60)
            logger.warning("Dependency recovered | service=%s | down_minutes=%s", service, minutes)
            self._fire(f"✅ {SERVICE_LABELS.get(service, service)} חזר לעבוד (היה למטה ~{minutes} דק׳).")
            state.down_since = None

    def record_failure(self, service: str, error: BaseException | str) -> None:
        state = self._services.setdefault(service, _ServiceHealth())
        state.consecutive_failures += 1
        state.last_error = _short_error(error)
        logger.warning(
            "Dependency call failed | service=%s | consecutive=%s | error=%s",
            service,
            state.consecutive_failures,
            state.last_error,
        )
        if not state.down and state.consecutive_failures >= self.failure_threshold:
            state.down = True
            state.down_since = time.time()
            self._fire(
                f"🚨 {SERVICE_LABELS.get(service, service)} לא עונה "
                f"({state.consecutive_failures} כישלונות ברצף).\nשגיאה: {state.last_error}"
            )

    def _fire(self, text: str) -> None:
        if self._notify is None:
            logger.warning("Health alert not sent — no notifier configured | text=%s", text)
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            logger.warning("Health alert not sent — no running loop | text=%s", text)
            return
        task = loop.create_task(self._safe_notify(text))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def _safe_notify(self, text: str) -> None:
        try:
            await self._notify(text)  # type: ignore[misc]
        except Exception as exc:  # never let alerting crash anything
            logger.warning("Health alert delivery failed | error=%s", _short_error(exc))


def _short_error(error: BaseException | str) -> str:
    if isinstance(error, BaseException):
        text = f"{type(error).__name__}: {error}"
    else:
        text = str(error)
    return text[:300]


async def retry_with_backoff(
    fn: Callable[[], Awaitable[object]],
    *,
    what: str,
    initial_delay: float = 2.0,
    max_delay: float = 300.0,
    max_attempts: int | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> object:
    """Call ``fn`` until it succeeds, doubling the wait each time (capped).

    ``max_attempts=None`` retries forever — used at startup so the bot keeps
    running (and answering what it can) while Supabase is unreachable.
    """
    delay = initial_delay
    attempt = 0
    while True:
        attempt += 1
        try:
            return await fn()
        except Exception as exc:
            if max_attempts is not None and attempt >= max_attempts:
                raise
            logger.warning(
                "%s failed (attempt %s); retrying in %.0fs | error=%s",
                what,
                attempt,
                delay,
                _short_error(exc),
            )
            await sleep(delay)
            delay = min(max_delay, delay * 2)


def admin_ids(configured: Iterable[int], db_admins: Iterable[int]) -> list[int]:
    seen: list[int] = []
    for value in [*configured, *db_admins]:
        if value not in seen:
            seen.append(value)
    return seen
