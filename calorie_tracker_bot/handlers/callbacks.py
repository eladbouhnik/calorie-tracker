"""Single entry point for inline-keyboard buttons; delegates by feature."""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from telegram import Update
from telegram.ext import ContextTypes

from ..formatting import format_day_detail
from ..localization import message
from ..services import (
    get_services,
    is_admin,
    load_profile_and_plan,
    missing_profile_or_plan_message,
    resolve_target_id,
    telegram_id_of,
    view_banner,
)
from .commands import generate_and_send_suggestions
from .keyboards import dismiss_keyboard, short_day_label
from .meals import handle_meal_callback
from .onboarding_flow import process_plan_accept, process_reset_plan
from .reminder_settings import handle_reminder_callback

logger = logging.getLogger(__name__)


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    services = get_services(context)
    telegram_id = telegram_id_of(update)
    data = query.data or ""
    logger.info("Callback | telegram_id=%s | data=%s", telegram_id, data)

    if await handle_meal_callback(query, services, telegram_id, data):
        return
    if await handle_reminder_callback(query, services, telegram_id, data):
        return

    if data == "plan_accept":
        await dismiss_keyboard(query)
        await process_plan_accept(query.message, services, telegram_id)
    elif data == "plan_change":
        await dismiss_keyboard(query)
        await query.message.reply_text(message("plan_change_prompt"))
    elif data == "reset_plan_confirm":
        await dismiss_keyboard(query)
        await process_reset_plan(query.message, services, telegram_id)
    elif data == "reset_plan_cancel":
        await dismiss_keyboard(query)

    elif data.startswith("suggestion_pick_"):
        await dismiss_keyboard(query)
        suggestion = services.state.pending_suggestion_feedback.pop(telegram_id, None)
        if suggestion:
            idx = int(data.split("_")[-1])
            await services.repo.save_meal_suggestion_feedback(
                user_id=suggestion["user_id"],
                suggestion_id=suggestion["id"],
                feedback_text=f"בחר אפשרות {idx + 1}",
                selected_option_index=idx,
            )
        await query.message.reply_text(message("suggestion_saved"))
    elif data == "suggestion_feedback":
        await dismiss_keyboard(query)
        if telegram_id in services.state.pending_suggestion_feedback:
            await query.message.reply_text("מה לא מצא חן בעיניך? אכתוב הצעות חדשות בהתאם 📝")
    elif data == "suggestion_regenerate":
        await dismiss_keyboard(query)
        suggestion = services.state.pending_suggestion_feedback.pop(telegram_id, None)
        if suggestion:
            await services.repo.save_meal_suggestion_feedback(
                user_id=suggestion["user_id"],
                suggestion_id=suggestion["id"],
                feedback_text="ביקש הצעות חדשות",
                selected_option_index=None,
            )
        await generate_and_send_suggestions(query.message, services, telegram_id, regenerated=True)
    elif data == "suggestion_dismiss":
        await dismiss_keyboard(query)
        services.state.pending_suggestion_feedback.pop(telegram_id, None)

    elif data.startswith("stats_day_"):
        date_str = data[len("stats_day_"):]
        target_id = resolve_target_id(services, telegram_id)
        loaded = await load_profile_and_plan(services, target_id)
        if not loaded:
            await query.message.reply_text(await missing_profile_or_plan_message(services, target_id))
            return
        user_row, _profile, plan = loaded
        tz = services.tz
        target_date = date.fromisoformat(date_str)
        day_start = datetime(target_date.year, target_date.month, target_date.day, tzinfo=tz)
        totals, meals = await services.repo.day_overview(
            user_row["id"], day_start.isoformat(), (day_start + timedelta(days=1)).isoformat()
        )
        banner = view_banner(telegram_id, target_id, user_row)
        await query.message.reply_text(banner + format_day_detail(short_day_label(date_str), totals, plan, meals, tz=tz))

    elif data.startswith("admin_pick_"):
        await dismiss_keyboard(query)
        if not await is_admin(services, telegram_id):
            await query.message.reply_text(message("admin_only"))
            return
        target_id = int(data[len("admin_pick_"):])
        target_row = await services.repo.get_user_by_telegram_id(target_id)
        if not target_row:
            await query.message.reply_text(message("admin_no_users"))
            return
        services.state.admin_view_target[telegram_id] = target_id
        await query.message.reply_text(message("admin_now_viewing").format(name=target_row.get("name") or str(target_id)))
    elif data == "admin_exit":
        await dismiss_keyboard(query)
        existed = services.state.admin_view_target.pop(telegram_id, None) is not None
        await query.message.reply_text(message("admin_view_exited") if existed else message("admin_not_viewing"))
    else:
        logger.info("Unknown callback ignored | data=%s", data)
