"""Routes a plain text message to whatever the user is in the middle of."""
from __future__ import annotations

import logging

from telegram import Update
from telegram.ext import ContextTypes

from ..localization import message
from ..services import Services, get_services, telegram_id_of
from .commands import (
    halavi,
    handle_suggestion_freeform_feedback,
    parse_weight,
    plan_food,
    save_weight,
    stats_command,
    today_command,
    week_command,
)
from .meals import handle_meal_review_text, handle_text_meal_prompt_reply, process_text_meal
from .onboarding_flow import handle_onboarding_text, handle_password, handle_plan_review_text

logger = logging.getLogger(__name__)


def state_name(services: Services, telegram_id: int) -> str:
    s = services.state
    if telegram_id in s.pending_password:
        return "pending_password"
    if telegram_id in s.pending_text_meal:
        return "pending_text_meal"
    if telegram_id in s.pending_weight_entry:
        return "pending_weight"
    if telegram_id in s.onboarding_steps:
        return f"onboarding:{s.onboarding_steps[telegram_id].value}"
    if telegram_id in s.pending_plans:
        return "pending_plan"
    if telegram_id in s.pending_meals:
        return "pending_meal"
    if telegram_id in s.pending_suggestion_feedback:
        return "pending_suggestion_feedback"
    return "idle"


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = get_services(context)
    telegram_id = telegram_id_of(update)
    text = (update.effective_message.text or "").strip()
    state = state_name(services, telegram_id)
    logger.info("Text message | telegram_id=%s | length=%s | state=%s", telegram_id, len(text), state)

    lowered = text.lower()
    if lowered.startswith("/plan-food"):
        await plan_food(update, context)
        return
    if lowered.startswith("/halavi"):
        await halavi(update, context)
        return

    if state == "pending_password":
        await handle_password(update, services, telegram_id, text)
    elif state == "pending_text_meal":
        services.state.pending_text_meal.discard(telegram_id)
        await handle_text_meal_prompt_reply(update, services, telegram_id, text)
    elif state == "pending_weight":
        weight = parse_weight(text)
        if weight is None:
            await update.effective_message.reply_text(message("weight_entry_prompt"))
            return
        services.state.pending_weight_entry.discard(telegram_id)
        row = await services.repo.get_user_by_telegram_id(telegram_id)
        if not row:
            await update.effective_message.reply_text(message("need_onboarding"))
            return
        await save_weight(update, services, row, weight)
    elif state.startswith("onboarding:"):
        await handle_onboarding_text(update, services, telegram_id, text)
    elif state == "pending_plan":
        await handle_plan_review_text(update, services, telegram_id, text)
    elif state == "pending_meal":
        await handle_meal_review_text(update, services, telegram_id, text)
    elif state == "pending_suggestion_feedback":
        await handle_suggestion_freeform_feedback(update, services, telegram_id, text)
    else:
        await _free_text(update, context, services, telegram_id, text)


# Free-text intents that are answered by an existing command's output.
_INTENT_COMMANDS = {
    "show_today": today_command,
    "show_week": week_command,
    "show_stats": stats_command,
    "suggest_meal": plan_food,
    "halavi": halavi,
}


async def _free_text(
    update: Update, context: ContextTypes.DEFAULT_TYPE, services: Services, telegram_id: int, text: str
) -> None:
    row = await services.repo.get_user_by_telegram_id(telegram_id)
    if not row:
        await update.effective_message.reply_text(message("intro_no_profile"))
        return
    plan_row = await services.repo.get_active_plan(row["id"])
    if not plan_row:
        await update.effective_message.reply_text(message("intro_no_plan"))
        return
    profile = services.repo.user_profile_from_row(row)
    plan = services.repo.plan_from_row(plan_row)
    today_totals = await services.repo.daily_macro_totals(row["id"], *services.day_window())
    history = services.state.chat_histories.get(telegram_id, [])
    intent = await services.ai.classify_and_respond(text, profile, plan, today_totals, history)
    logger.info("Free text classified | telegram_id=%s | intent=%s", telegram_id, intent.intent)
    if intent.intent == "food_log":
        await process_text_meal(update, services, telegram_id, profile, text, meal=intent.food_identification)
        return
    command = _INTENT_COMMANDS.get(intent.intent)
    if command is not None:
        context.args = []
        await command(update, context)
        return
    if intent.intent in ("log_weight", "weight_prompt"):
        weight = parse_weight(str(intent.weight_kg)) if intent.weight_kg is not None else None
        if intent.intent == "log_weight" and weight is not None:
            await save_weight(update, services, row, weight)
        else:
            services.state.pending_weight_entry.add(telegram_id)
            await update.effective_message.reply_text(message("weight_entry_prompt"))
        return
    chat_history = services.state.chat_histories.setdefault(telegram_id, [])
    chat_history.extend([{"role": "user", "content": text}, {"role": "assistant", "content": intent.reply}])
    services.state.chat_histories[telegram_id] = chat_history[-6:]
    await update.effective_message.reply_text(intent.reply)
