"""Daily reminders.

    08:00  weigh_in       — only if the user hasn't logged a weight today
    13:30  log_nudge      — only if nothing was logged today
    21:00  daily_summary  — real numbers for the day
    18:00  abs            — with "done" / "later" buttons (later = snooze 1 hour)

Each one can be switched on/off per user with /reminders (stored in reminders.enabled).
"""
from __future__ import annotations

import logging
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Awaitable, Callable
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from .formatting import format_daily_reminder_summary

logger = logging.getLogger(__name__)

ABS_SNOOZE_MINUTES = 60
# Don't snooze abs past this hour — just let the day end.
ABS_SNOOZE_LAST_HOUR = 23


@dataclass(frozen=True)
class ReminderDef:
    key: str
    hour: int
    minute: int
    label: str

    @property
    def schedule(self) -> str:
        return f"*@{self.hour:02d}:{self.minute:02d}"

    @property
    def time_text(self) -> str:
        return f"{self.hour:02d}:{self.minute:02d}"


WEIGH_IN = ReminderDef("weigh_in", 8, 0, "⚖️ שקילת בוקר")
LOG_NUDGE = ReminderDef("log_nudge", 13, 30, "🍽️ תזכורת רישום")
ABS = ReminderDef("abs", 18, 0, "🔥 אימון בטן")
DAILY_SUMMARY = ReminderDef("daily_summary", 21, 0, "📊 סיכום יומי")

REMINDERS: tuple[ReminderDef, ...] = (WEIGH_IN, LOG_NUDGE, ABS, DAILY_SUMMARY)
REMINDERS_BY_KEY = {r.key: r for r in REMINDERS}

WEIGH_IN_TEXT = "⚖️ בוקר טוב! עוד לא נשקלת היום — עלה על המשקל ושלח /weight עם המספר (למשל /weight 73.5)."
LOG_NUDGE_TEXT = "🍽️ עוד לא נרשמה אף ארוחה היום. שלח תמונה של מה שאכלת, או /log לרישום בטקסט."
ABS_TEXT = "🔥 זמן לסט בטן! עשית כבר היום?"
ABS_LATER_TEXT = "⏰ חזרתי — עכשיו זמן טוב לסט בטן? 💪"

# Personal variants for the user IDs listed in SPECIAL_ABS_TELEGRAM_IDS (.env).
# {name} is filled from the user's profile, so no personal data lives in the code.
SPECIAL_ABS_TEXTS = (
    "{name}, את הכי מושלמת בעולם 💕 קדימה סט בטן 🔥",
    "{name} היפה — בטן של היום כבר היתה? 😊🔥",
    "{name}, את מדהימה! אל תשכחי את הבטן של היום 🔥",
    "{name}, הכי יפה בעולם — זמן לסט בטן קצר 💪",
)
SPECIAL_ABS_LATER_TEXTS = (
    "{name}, הגיע הזמן! 🔥 קדימה סט בטן עכשיו 💕",
    "הפסקה נגמרה {name} — קדימה! 💪",
    "חזרנו! {name} — בטן עכשיו 💕🔥",
)


def default_settings(abs_workout: bool) -> dict[str, bool]:
    return {r.key: (abs_workout if r.key == ABS.key else True) for r in REMINDERS}


def abs_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[
            InlineKeyboardButton("✅ עשיתי היום", callback_data="abs_done"),
            InlineKeyboardButton("⏰ אחר כך", callback_data="abs_later"),
        ]]
    )


def settings_keyboard(settings: dict[str, bool]) -> InlineKeyboardMarkup:
    rows = []
    for reminder in REMINDERS:
        on = settings.get(reminder.key, False)
        mark = "🟢" if on else "⚪️"
        rows.append([
            InlineKeyboardButton(
                f"{mark} {reminder.label} {reminder.time_text} — {'פעיל' if on else 'כבוי'}",
                callback_data=f"rem_toggle_{reminder.key}",
            )
        ])
    rows.append([InlineKeyboardButton("✔️ סגור", callback_data="rem_close")])
    return InlineKeyboardMarkup(rows)


@dataclass(frozen=True)
class Outgoing:
    text: str
    reply_markup: Any = None


class ReminderService:
    """Decides *whether* and *what* to send; also owns the APScheduler jobs."""

    def __init__(
        self,
        repo: Any,  # AsyncRepository
        state: Any,  # RuntimeState
        timezone_name: str,
        special_abs_ids: tuple[int, ...] = (),
        now_fn: Callable[[], datetime] | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self.repo = repo
        self.state = state
        self.timezone = ZoneInfo(timezone_name)
        self.special_abs_ids = set(special_abs_ids)
        self._now_fn = now_fn
        self._rng = rng or random.Random()
        self.scheduler = AsyncIOScheduler(timezone=self.timezone)
        self._send: Callable[..., Awaitable[Any]] | None = None

    # ── time helpers ────────────────────────────────────────────────────────

    def now(self) -> datetime:
        return self._now_fn() if self._now_fn else datetime.now(self.timezone)

    def today(self) -> date:
        return self.now().date()

    def day_window(self) -> tuple[str, str]:
        now = self.now()
        start = datetime(now.year, now.month, now.day, tzinfo=self.timezone)
        return start.isoformat(), (start + timedelta(days=1)).isoformat()

    # ── decision logic (unit tested) ────────────────────────────────────────

    async def compose(self, telegram_id: int, key: str) -> Outgoing | None:
        """Message to send now, or None when the reminder should be skipped."""
        user = await self.repo.get_user_by_telegram_id(telegram_id)
        if not user:
            return None
        start, end = self.day_window()

        if key == WEIGH_IN.key:
            if await self.repo.has_weight_between(user["id"], start, end):
                return None
            return Outgoing(WEIGH_IN_TEXT)

        if key == LOG_NUDGE.key:
            if await self.repo.count_foods_between(user["id"], start, end) > 0:
                return None
            return Outgoing(LOG_NUDGE_TEXT)

        if key == DAILY_SUMMARY.key:
            plan_row = await self.repo.get_active_plan(user["id"])
            if not plan_row:
                return None
            plan = self.repo.plan_from_row(plan_row)
            totals, meals = await self.repo.day_overview(user["id"], start, end)
            return Outgoing(format_daily_reminder_summary(totals, plan, meals))

        if key in (ABS.key, "abs_later"):
            if self.state.abs_done_today.get(telegram_id) == self.today():
                return None
            return Outgoing(self._abs_text(telegram_id, user, later=key == "abs_later"), abs_keyboard())

        logger.warning("Unknown reminder key | key=%s", key)
        return None

    def _abs_text(self, telegram_id: int, user: dict[str, Any], later: bool) -> str:
        if telegram_id in self.special_abs_ids:
            name = (user.get("name") or "").strip() or "יפה"
            pool = SPECIAL_ABS_LATER_TEXTS if later else SPECIAL_ABS_TEXTS
            return self._rng.choice(pool).format(name=name)
        return ABS_LATER_TEXT if later else ABS_TEXT

    # ── delivery & scheduling ───────────────────────────────────────────────

    def set_send_message(self, send_fn: Callable[..., Awaitable[Any]]) -> None:
        self._send = send_fn

    async def deliver(self, telegram_id: int, key: str) -> None:
        try:
            outgoing = await self.compose(telegram_id, key)
        except Exception as exc:
            logger.warning("Reminder compose failed | telegram_id=%s | key=%s | error=%s", telegram_id, key, exc)
            return
        if outgoing is None:
            logger.info("Reminder skipped | telegram_id=%s | key=%s", telegram_id, key)
            return
        if self._send is None:
            logger.error("Reminder not sent — send_message not configured | telegram_id=%s", telegram_id)
            return
        try:
            await self._send(chat_id=telegram_id, text=outgoing.text, reply_markup=outgoing.reply_markup)
            logger.info("Reminder sent | telegram_id=%s | key=%s", telegram_id, key)
        except Exception as exc:
            logger.warning("Reminder delivery failed | telegram_id=%s | key=%s | error=%s", telegram_id, key, exc)

    def start(self) -> None:
        if not self.scheduler.running:
            self.scheduler.start()
            logger.info("Reminder scheduler started | timezone=%s", self.timezone)

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)

    def schedule_for_user(self, telegram_id: int, settings: dict[str, bool]) -> list[str]:
        """(Re)create this user's jobs for every enabled reminder. Returns scheduled keys."""
        self.clear_user(telegram_id)
        scheduled = []
        for reminder in REMINDERS:
            if not settings.get(reminder.key, False):
                continue
            self.scheduler.add_job(
                self.deliver,
                trigger="cron",
                hour=reminder.hour,
                minute=reminder.minute,
                args=[telegram_id, reminder.key],
                id=f"{telegram_id}:{reminder.key}",
                replace_existing=True,
                misfire_grace_time=600,
                coalesce=True,
            )
            scheduled.append(reminder.key)
        logger.info("Reminders scheduled | telegram_id=%s | keys=%s", telegram_id, scheduled)
        return scheduled

    def snooze_abs(self, telegram_id: int, minutes: int = ABS_SNOOZE_MINUTES) -> datetime | None:
        run_at = self.now() + timedelta(minutes=minutes)
        if run_at.date() != self.today() or run_at.hour >= ABS_SNOOZE_LAST_HOUR:
            return None
        self.scheduler.add_job(
            self.deliver,
            trigger="date",
            run_date=run_at,
            args=[telegram_id, "abs_later"],
            id=f"{telegram_id}:abs_later",
            replace_existing=True,
            misfire_grace_time=600,
        )
        return run_at

    def cancel_snooze(self, telegram_id: int) -> None:
        job = self.scheduler.get_job(f"{telegram_id}:abs_later")
        if job:
            job.remove()

    def scheduled_keys(self, telegram_id: int) -> list[str]:
        prefix = f"{telegram_id}:"
        return sorted(job.id[len(prefix):] for job in self.scheduler.get_jobs() if job.id.startswith(prefix))

    def clear_user(self, telegram_id: int) -> None:
        prefix = f"{telegram_id}:"
        for job in self.scheduler.get_jobs():
            if job.id.startswith(prefix) and not job.id.endswith(":abs_later"):
                job.remove()

    def add_daily_job(self, fn: Callable[[], Awaitable[Any]], job_id: str, hour: int, minute: int) -> None:
        self.scheduler.add_job(fn, trigger="cron", hour=hour, minute=minute, id=job_id, replace_existing=True)

    def add_interval_job(self, fn: Callable[[], Awaitable[Any]], job_id: str, minutes: int) -> None:
        self.scheduler.add_job(fn, trigger="interval", minutes=minutes, id=job_id, replace_existing=True)


async def restore_user_reminders(repo: Any, reminders: ReminderService, user_row: dict[str, Any]) -> dict[str, bool]:
    """Ensure the user's reminder rows exist (defaults never overwrite a choice) and schedule them."""
    defaults = default_settings(bool(user_row.get("abs_workout")))
    settings = await repo.ensure_reminder_rows(
        user_row["id"],
        {key: (REMINDERS_BY_KEY[key].schedule, enabled) for key, enabled in defaults.items()},
    )
    reminders.schedule_for_user(int(user_row["telegram_id"]), settings)
    return settings
