"""/reminders — switch each reminder on/off; abs done/later buttons."""
from __future__ import annotations

import logging
from typing import Any

from telegram import Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from ..localization import message
from ..reminders import REMINDERS_BY_KEY, default_settings, settings_keyboard
from ..services import Services, get_services, telegram_id_of
from .keyboards import dismiss_keyboard

logger = logging.getLogger(__name__)


async def reminders_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = get_services(context)
    telegram_id = telegram_id_of(update)
    settings = await _current_settings(services, telegram_id)
    if settings is None:
        await update.effective_message.reply_text(message("need_onboarding"))
        return
    await update.effective_message.reply_text(message("reminders_menu"), reply_markup=settings_keyboard(settings))


async def _current_settings(services: Services, telegram_id: int) -> dict[str, bool] | None:
    row = await services.repo.get_user_by_telegram_id(telegram_id)
    if not row:
        return None
    defaults = default_settings(bool(row.get("abs_workout")))
    return await services.repo.ensure_reminder_rows(
        row["id"], {key: (REMINDERS_BY_KEY[key].schedule, on) for key, on in defaults.items()}
    )


async def handle_reminder_callback(query: Any, services: Services, telegram_id: int, data: str) -> bool:
    if data.startswith("rem_toggle_"):
        key = data[len("rem_toggle_"):]
        reminder = REMINDERS_BY_KEY.get(key)
        row = await services.repo.get_user_by_telegram_id(telegram_id)
        if reminder is None or not row:
            return True
        settings = await _current_settings(services, telegram_id) or {}
        settings[key] = not settings.get(key, False)
        await services.repo.set_reminder_enabled(row["id"], key, reminder.schedule, settings[key])
        has_plan = bool(row.get("plan_id"))
        if has_plan:
            services.reminders.schedule_for_user(telegram_id, settings)
        logger.info("Reminder toggled | telegram_id=%s | key=%s | enabled=%s", telegram_id, key, settings[key])
        try:
            await query.edit_message_reply_markup(reply_markup=settings_keyboard(settings))
        except BadRequest:
            pass
        return True

    if data == "rem_close":
        await dismiss_keyboard(query)
        return True

    if data == "abs_done":
        await dismiss_keyboard(query)
        services.state.abs_done_today[telegram_id] = services.now().date()
        services.reminders.cancel_snooze(telegram_id)
        await services.store.abs_done(telegram_id)
        await query.message.reply_text("💪 כל הכבוד! לא יהיו יותר תזכורות בטן היום.")
        return True

    if data == "abs_later":
        await dismiss_keyboard(query)
        run_at = services.reminders.snooze_abs(telegram_id)
        if run_at is None:
            await query.message.reply_text("🌙 כבר מאוחר — נתראה מחר 👍")
        else:
            await query.message.reply_text(f"⏰ בסדר, אזכיר לך שוב ב-{run_at:%H:%M} 👍")
        return True

    return False
