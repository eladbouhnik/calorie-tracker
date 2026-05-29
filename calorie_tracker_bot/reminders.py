from __future__ import annotations

import logging
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Awaitable, Callable
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

if TYPE_CHECKING:
    from .runtime_state import RuntimeState

logger = logging.getLogger(__name__)

_WEIGHT_TEXT = "⚖️ בוקר טוב! זמן שקילה — עלה על המאזניים ושלח /weight עם המשקל שלך (לדוגמה: /weight 73.5)."

_GIRLFRIEND_ID = 7733441357

_GIRLFRIEND_ABS_VARIATIONS: dict[str, list[str]] = {
    "abs_morning": [
        "בוקר טוב עדן! 🌅 את הכי מושלמת בעולם — קדימה סט בטן של הבוקר 🔥",
        "בוקר טוב יפהפייה 💕 מוכנה לסט בטן קצר?",
        "עדן, את נראית מדהים — קדימה בטן בוקר! 🌅🔥",
        "בוקר טוב הכי יפה שיש! ☀️ נתחיל את היום עם סט בטן?",
        "עדן המושלמת — בוקר טוב! 💕 הגוף שלך מחכה לסט בטן 🔥",
    ],
    "abs_afternoon": [
        "עדן 💕 כבר עשית בטן היום?",
        "הכי יפה בעולם — כבר עשית בטן? 💪",
        "עדן, את מדהימה! אל תשכחי את הבטן של היום 🔥",
        "אמצע היום — זמן מושלם לסט בטן קצר 💪 קדימה עדן!",
        "עדן היפה — בטן של היום כבר היתה? 😊🔥",
    ],
    "abs_evening": [
        "עדן המושלמת 🌙 עוד יש זמן לסט בטן לפני הלילה!",
        "לפני שמסיימים את היום — עדן, קדימה בטן אחרון! 🔥",
        "עדן, את הכי נפלאה בעולם 💕 אל תוותרי על הבטן הלילה!",
        "הלילה מגיע — ולעדן היפה עוד יש סט בטן לעשות 🔥",
        "עדן 🌙 יום כמעט נגמר, אבל הבטן עוד לא. קדימה! 💪",
    ],
    "abs_later": [
        "עדן, הגיע הזמן! 🔥 קדימה סט בטן עכשיו 💕",
        "הכי יפה שיש — עכשיו הזמן לבטן! 💪",
        "עדן המדהימה — עכשיו! 🔥",
        "חזרנו! עדן — בטן עכשיו 💕🔥",
        "הפסקה נגמרה עדן — קדימה! 💪",
    ],
}

_ABS_KEYBOARD = InlineKeyboardMarkup([
    [
        InlineKeyboardButton("✅ עשיתי היום", callback_data="abs_done"),
        InlineKeyboardButton("⏰ אחר כך", callback_data="abs_later"),
    ]
])

# backward-compat alias
_ABS_DONE_KEYBOARD = _ABS_KEYBOARD


@dataclass(frozen=True)
class ReminderTemplate:
    reminder_type: str
    hour: int
    minute: int
    text: str
    ai_based: bool = False
    day_of_week: str = "*"


REGULAR_REMINDERS = [
    ReminderTemplate("water_morning", 10, 0, "💧 בוקר טוב! שתה כוס מים עכשיו — הרגל קטן שעושה הבדל גדול."),
    ReminderTemplate("water_afternoon", 15, 30, "💧 איך ההידרציה שלך? כוס מים עכשיו תעזור לך להגיע לסוף היום בקלות יותר."),
    ReminderTemplate("streak_nudge", 17, 0, "🍽️ עוד לא רשמת ארוחות היום? שלח תמונה או /log לרישום מהיר!"),
    ReminderTemplate("morale", 18, 0, "💪 עשית עבודה טובה היום. כל בחירה קטנה מצטברת — תמשיך כך."),
    ReminderTemplate("daily_summary", 21, 0, "📊 איך היום נראה? שלח /today לסיכום יומי מלא."),
]

ABS_REMINDERS = [
    ReminderTemplate("abs_morning", 9, 0, "🔥 בוקר טוב! מוכן לסט בטן של הבוקר?"),
    ReminderTemplate("abs_afternoon", 14, 0, "🔥 כבר עשית סט בטן היום?"),
    ReminderTemplate("abs_evening", 22, 0, "🔥 עוד יש זמן לסט בטן קצר היום. לא לוותר!"),
]

AI_REMINDERS = [
    ReminderTemplate("ai_breakfast", 8, 30, "🍳 מחפש רעיון לארוחת בוקר שמתאים לתוכנית שלך? שלח /plan_food.", ai_based=True),
    ReminderTemplate("ai_lunch", 12, 30, "🥗 הגיע הזמן לצהריים! רוצה הצעות שמתאימות למטרות שלך? שלח /plan_food.", ai_based=True),
    ReminderTemplate("ai_dinner", 19, 0, "🍽️ ארוחת ערב יכולה עדיין להתאים לתוכנית. שלח /plan_food לרעיונות.", ai_based=True),
]

WEIGHT_REMINDERS = [
    ReminderTemplate("weight_daily", 8, 0, _WEIGHT_TEXT),
]


class ReminderScheduler:
    def __init__(self, timezone_name: str) -> None:
        self.timezone = ZoneInfo(timezone_name)
        self.scheduler = AsyncIOScheduler(timezone=self.timezone)
        self._send: Callable[..., Awaitable[Any]] | None = None
        self._state: RuntimeState | None = None

    def set_send_message(self, send_fn: Callable[..., Awaitable[Any]]) -> None:
        self._send = send_fn
        logger.info("Reminder scheduler send_message configured")

    def set_state(self, state: RuntimeState) -> None:
        self._state = state
        logger.info("Reminder scheduler state configured")

    async def _deliver(self, telegram_id: int, text: str, reminder_type: str) -> None:
        if self._send is None:
            logger.error("Reminder delivery skipped — send_message not configured | telegram_id=%s", telegram_id)
            return

        if reminder_type.startswith("abs_") and self._state is not None:
            done_date = self._state.abs_done_today.get(telegram_id)
            if done_date == date.today():
                logger.info(
                    "Abs reminder skipped — already done today | telegram_id=%s | type=%s",
                    telegram_id,
                    reminder_type,
                )
                return

        if reminder_type == "streak_nudge" and self._state is not None:
            last_logged = self._state.last_meal_date.get(telegram_id)
            if last_logged == date.today():
                logger.info(
                    "Streak nudge skipped — meals already logged today | telegram_id=%s",
                    telegram_id,
                )
                return

        if reminder_type.startswith("abs_") and telegram_id == _GIRLFRIEND_ID:
            variations = _GIRLFRIEND_ABS_VARIATIONS.get(reminder_type)
            if variations:
                text = random.choice(variations)

        kwargs: dict[str, Any] = {"chat_id": telegram_id, "text": text}
        if reminder_type.startswith("abs_"):
            kwargs["reply_markup"] = _ABS_KEYBOARD

        try:
            await self._send(**kwargs)
        except Exception as exc:
            logger.warning(
                "Reminder delivery failed | telegram_id=%s | error=%s: %s",
                telegram_id,
                type(exc).__name__,
                exc,
            )

    def start(self) -> None:
        if not self.scheduler.running:
            self.scheduler.start()
            logger.info("Reminder scheduler started | timezone=%s", self.timezone)

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
            logger.info("Reminder scheduler stopped")

    def schedule_for_user(
        self,
        telegram_id: int,
        abs_enabled: bool,
    ) -> None:
        templates = [*REGULAR_REMINDERS, *AI_REMINDERS, *WEIGHT_REMINDERS]
        if abs_enabled:
            templates.extend(ABS_REMINDERS)

        logger.info(
            "Scheduling reminders for user | telegram_id=%s | count=%s | abs_enabled=%s",
            telegram_id,
            len(templates),
            abs_enabled,
        )
        self.clear_user(telegram_id)

        for template in templates:
            kwargs: dict = {
                "hour": template.hour,
                "minute": template.minute,
            }
            if template.day_of_week != "*":
                kwargs["day_of_week"] = template.day_of_week

            self.scheduler.add_job(
                self._deliver,
                trigger="cron",
                **kwargs,
                args=[telegram_id, template.text, template.reminder_type],
                id=f"{telegram_id}:{template.reminder_type}",
                replace_existing=True,
            )
        logger.info("Reminder jobs scheduled | telegram_id=%s | count=%s", telegram_id, len(templates))

    def schedule_abs_later(self, telegram_id: int, delay_minutes: int = 45) -> None:
        run_at = datetime.now(self.timezone) + timedelta(minutes=delay_minutes)
        if telegram_id == _GIRLFRIEND_ID:
            variations = _GIRLFRIEND_ABS_VARIATIONS.get("abs_later", [])
            text = random.choice(variations) if variations else "🔥 עדן — עכשיו הזמן!"
        else:
            text = "🔥 בסדר — הגיע הזמן לסט בטן קצר!"
        self.scheduler.add_job(
            self._deliver,
            trigger="date",
            run_date=run_at,
            args=[telegram_id, text, "abs_later"],
            id=f"{telegram_id}:abs_later",
            replace_existing=True,
        )
        logger.info("Abs later job scheduled | telegram_id=%s | delay_minutes=%s", telegram_id, delay_minutes)

    def clear_user(self, telegram_id: int) -> None:
        prefix = f"{telegram_id}:"
        removed = 0
        for job in self.scheduler.get_jobs():
            if job.id.startswith(prefix):
                job.remove()
                removed += 1
        if removed:
            logger.info("Existing reminder jobs cleared | telegram_id=%s | count=%s", telegram_id, removed)


def reminder_rows(abs_enabled: bool) -> list[dict[str, str | bool]]:
    templates = [*REGULAR_REMINDERS, *AI_REMINDERS, *WEIGHT_REMINDERS]
    if abs_enabled:
        templates.extend(ABS_REMINDERS)
    return [
        {
            "reminder_type": template.reminder_type,
            "schedule": f"{template.day_of_week}@{template.hour:02d}:{template.minute:02d}",
            "ai_based": template.ai_based,
            "text": template.text,
        }
        for template in templates
    ]
