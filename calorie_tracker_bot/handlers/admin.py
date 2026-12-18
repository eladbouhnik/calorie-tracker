"""Admin-only commands: /admin /questions /exit_view /test_reminders /health."""
from __future__ import annotations

import logging

from telegram import Update
from telegram.ext import ContextTypes

from ..localization import message
from ..reminders import REMINDERS
from ..services import get_services, is_admin, resolve_target_id, telegram_id_of
from .keyboards import admin_keyboard

logger = logging.getLogger(__name__)


async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = get_services(context)
    telegram_id = telegram_id_of(update)
    if not await is_admin(services, telegram_id):
        await update.effective_message.reply_text(message("admin_only"))
        return
    users = await services.repo.list_users()
    if not users:
        await update.effective_message.reply_text(message("admin_no_users"))
        return
    await update.effective_message.reply_text(message("admin_menu_title"), reply_markup=admin_keyboard(users))


async def questions_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = get_services(context)
    telegram_id = telegram_id_of(update)
    if not await is_admin(services, telegram_id):
        await update.effective_message.reply_text(message("admin_only"))
        return
    target_id = resolve_target_id(services, telegram_id)
    target_row = await services.repo.get_user_by_telegram_id(target_id)
    name = (target_row or {}).get("name") or str(target_id)
    history = services.state.chat_histories.get(target_id, [])
    if not history:
        await update.effective_message.reply_text(message("questions_none").format(name=name))
        return
    lines = [f"{'👤' if turn.get('role') == 'user' else '🤖'} {turn.get('content', '')}" for turn in history]
    await update.effective_message.reply_text(message("questions_header").format(name=name) + "\n".join(lines))


async def exit_view_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = get_services(context)
    existed = services.state.admin_view_target.pop(telegram_id_of(update), None) is not None
    await update.effective_message.reply_text(message("admin_view_exited") if existed else message("admin_not_viewing"))


async def test_reminders_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Shows what each reminder would send to *you* right now (or that it would be skipped)."""
    services = get_services(context)
    telegram_id = telegram_id_of(update)
    if not await is_admin(services, telegram_id):
        await update.effective_message.reply_text(message("admin_only"))
        return
    scheduled = services.reminders.scheduled_keys(telegram_id)
    await update.effective_message.reply_text(
        "🧪 בדיקת תזכורות\nמתוזמנות אצלך: " + (", ".join(scheduled) or "אין")
    )
    for reminder in REMINDERS:
        outgoing = await services.reminders.compose(telegram_id, reminder.key)
        if outgoing is None:
            await update.effective_message.reply_text(f"[{reminder.key} {reminder.time_text}] — היתה מדולגת עכשיו")
        else:
            await update.effective_message.reply_text(
                f"[{reminder.key} {reminder.time_text}]\n{outgoing.text}", reply_markup=outgoing.reply_markup
            )


async def health_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = get_services(context)
    telegram_id = telegram_id_of(update)
    if not await is_admin(services, telegram_id):
        await update.effective_message.reply_text(message("admin_only"))
        return
    lines = ["🩺 מצב שירותים"]
    for name, check in (("Supabase", services.repo.ping), ("OpenAI", services.ai.ping)):
        try:
            await check()
            lines.append(f"✅ {name}")
        except Exception as exc:
            lines.append(f"❌ {name}: {type(exc).__name__}")
    s = services.settings
    lines.append(f"\nמודלים: vision={s.openai_vision_model} | chat={s.openai_chat_model} | plan={s.openai_plan_model}")
    await update.effective_message.reply_text("\n".join(lines))
