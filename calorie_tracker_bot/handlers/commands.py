"""User commands: /help /today /week /stats /weight /halavi /log /edit /delete /plan_food."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from ..formatting import (
    format_all_time_stats,
    format_meal_suggestions,
    format_today_summary,
    format_week_summary,
    format_weight_logged,
)
from ..halavi import get_halavi_status
from ..localization import message
from ..plan_formula import check_weight_divergence
from ..services import (
    Services,
    get_services,
    load_profile_and_plan,
    missing_profile_or_plan_message,
    resolve_target_id,
    telegram_id_of,
    view_banner,
)
from .keyboards import meal_selection_keyboard, short_day_label, suggestion_keyboard
from .meals import do_delete_confirm, do_edit_meal, process_text_meal

logger = logging.getLogger(__name__)


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(message("help"))


async def today_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = get_services(context)
    telegram_id = telegram_id_of(update)
    target_id = resolve_target_id(services, telegram_id)
    loaded = await load_profile_and_plan(services, target_id)
    if not loaded:
        await update.effective_message.reply_text(await missing_profile_or_plan_message(services, target_id))
        return
    user_row, _profile, plan = loaded
    banner = view_banner(telegram_id, target_id, user_row)
    now = services.now()
    totals, meals = await services.repo.day_overview(user_row["id"], *services.day_window(now))
    if not meals:
        await update.effective_message.reply_text(banner + message("today_no_meals"))
        return
    await update.effective_message.reply_text(banner + format_today_summary(totals, plan, meals, now=now))


async def week_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = get_services(context)
    telegram_id = telegram_id_of(update)
    target_id = resolve_target_id(services, telegram_id)
    loaded = await load_profile_and_plan(services, target_id)
    if not loaded:
        await update.effective_message.reply_text(await missing_profile_or_plan_message(services, target_id))
        return
    user_row, _profile, plan = loaded
    banner = view_banner(telegram_id, target_id, user_row)
    weekly = await services.repo.weekly_summary(user_row["id"], services.settings.app_timezone)
    if not any(d.get("meals", 0) > 0 for d in weekly):
        await update.effective_message.reply_text(banner + message("week_no_data"))
        return
    day_buttons = [
        InlineKeyboardButton(short_day_label(d["date"]), callback_data=f"stats_day_{d['date']}")
        for d in weekly
        if d.get("meals", 0) > 0
    ]
    markup = InlineKeyboardMarkup([day_buttons[i:i + 4] for i in range(0, len(day_buttons), 4)])
    await update.effective_message.reply_text(banner + format_week_summary(weekly, plan), reply_markup=markup)


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = get_services(context)
    telegram_id = telegram_id_of(update)
    target_id = resolve_target_id(services, telegram_id)
    loaded = await load_profile_and_plan(services, target_id)
    if not loaded:
        await update.effective_message.reply_text(await missing_profile_or_plan_message(services, target_id))
        return
    user_row, _profile, plan = loaded
    banner = view_banner(telegram_id, target_id, user_row)
    stats = await services.repo.all_time_stats(user_row["id"], services.settings.app_timezone)
    if not stats.get("has_data"):
        await update.effective_message.reply_text(banner + message("stats_no_data"))
        return
    await update.effective_message.reply_text(banner + format_all_time_stats(stats, plan))


def parse_weight(raw: str) -> float | None:
    try:
        value = float(raw.strip().replace(",", "."))
    except ValueError:
        return None
    return value if 25 <= value <= 400 else None


async def weight_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = get_services(context)
    telegram_id = telegram_id_of(update)
    row = await services.repo.get_user_by_telegram_id(telegram_id)
    if not row:
        await update.effective_message.reply_text(message("need_onboarding"))
        return
    args = context.args or []
    weight = parse_weight(args[0]) if args else None
    if weight is None:
        services.state.pending_weight_entry.add(telegram_id)
        await update.effective_message.reply_text(message("weight_entry_prompt"))
        return
    await save_weight(update, services, row, weight)


async def save_weight(update: Update, services: Services, user_row: dict[str, Any], weight_kg: float) -> None:
    await services.repo.log_weight(user_row["id"], weight_kg)
    recent = await services.repo.recent_weights(user_row["id"], limit=30)
    await update.effective_message.reply_text(format_weight_logged(weight_kg, recent))
    profile = services.repo.user_profile_from_row(user_row)
    divergence = check_weight_divergence(recent, profile.goal_type.value, profile.goal_rate_kg_per_week)
    if divergence:
        await update.effective_message.reply_text(divergence)


async def halavi(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = get_services(context)
    telegram_id = telegram_id_of(update)
    row = await services.repo.get_user_by_telegram_id(telegram_id)
    if not row:
        await update.effective_message.reply_text(message("need_onboarding"))
        return
    latest = await services.repo.latest_meat_meal_at(row["id"])
    status = get_halavi_status(latest, services.now())
    await update.effective_message.reply_text(status.message)


async def log_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = get_services(context)
    telegram_id = telegram_id_of(update)
    loaded = await load_profile_and_plan(services, telegram_id)
    if not loaded:
        await update.effective_message.reply_text(await missing_profile_or_plan_message(services, telegram_id))
        return
    text = " ".join(context.args or []).strip()
    if text:
        await process_text_meal(update, services, telegram_id, loaded[1], text)
    else:
        services.state.pending_text_meal.add(telegram_id)
        await update.effective_message.reply_text(message("log_prompt"))


async def edit_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _pick_meal(update, context, editing=True)


async def delete_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _pick_meal(update, context, editing=False)


async def _pick_meal(update: Update, context: ContextTypes.DEFAULT_TYPE, editing: bool) -> None:
    services = get_services(context)
    telegram_id = telegram_id_of(update)
    row = await services.repo.get_user_by_telegram_id(telegram_id)
    if not row:
        await update.effective_message.reply_text(message("need_onboarding"))
        return
    meals = await services.repo.recent_foods(row["id"], limit=10)
    if not meals:
        await update.effective_message.reply_text(message("no_meal_to_edit" if editing else "no_meal_to_delete"))
        return
    if len(meals) == 1:
        action = do_edit_meal if editing else do_delete_confirm
        await action(update.effective_message, services, telegram_id, meals[0])
        return
    target = services.state.pending_edit_list if editing else services.state.pending_delete_list
    target[telegram_id] = [m["id"] for m in meals]
    await update.effective_message.reply_text(
        "בחר ארוחה לעריכה:" if editing else "בחר ארוחה למחיקה:",
        reply_markup=meal_selection_keyboard(meals, "edit_sel" if editing else "del_sel"),
    )


# ── Meal suggestions ─────────────────────────────────────────────────────────

async def plan_food(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = get_services(context)
    await generate_and_send_suggestions(update.effective_message, services, telegram_id_of(update))


async def generate_and_send_suggestions(msg: Any, services: Services, telegram_id: int, regenerated: bool = False) -> None:
    loaded = await load_profile_and_plan(services, telegram_id)
    if not loaded:
        await msg.reply_text(await missing_profile_or_plan_message(services, telegram_id))
        return
    user_row, profile, plan = loaded
    now = services.now()
    # Three independent reads at once instead of one after another.
    today_foods, feedback, history = await asyncio.gather(
        services.repo.foods_between(user_row["id"], *services.day_window(now)),
        services.repo.recent_suggestion_feedback(user_row["id"]),
        services.repo.recent_foods(user_row["id"], limit=20),
    )
    response = await services.ai.suggest_meals(profile, plan, today_foods, feedback, now, history)
    context_info: dict[str, Any] = {"now": now.isoformat(), "today_food_count": len(today_foods)}
    if regenerated:
        context_info["regenerated"] = True
    suggestion = await services.repo.save_meal_suggestion(
        user_id=user_row["id"],
        options=[option.model_dump(mode="json") for option in response.options],
        context=context_info,
    )
    services.state.pending_suggestion_feedback[telegram_id] = {
        "id": suggestion["id"],
        "user_id": user_row["id"],
    }
    await msg.reply_text(
        f"{message('plan_food_intro')}\n\n{format_meal_suggestions(response)}",
        reply_markup=suggestion_keyboard(),
    )


async def handle_suggestion_freeform_feedback(update: Update, services: Services, telegram_id: int, text: str) -> None:
    suggestion = services.state.pending_suggestion_feedback.pop(telegram_id, None)
    if not suggestion:
        return
    await services.repo.save_meal_suggestion_feedback(
        user_id=suggestion["user_id"],
        suggestion_id=suggestion["id"],
        feedback_text=text,
        selected_option_index=None,
    )
    await generate_and_send_suggestions(update.effective_message, services, telegram_id, regenerated=True)
