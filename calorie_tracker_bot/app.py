from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)
from telegram.request import HTTPXRequest

from .config import Settings
from .domain import DietPlan, FoodAnalysis, FoodItemEstimate, MealIdentification, UserProfile
from .formatting import (
    format_all_time_stats,
    format_day_detail,
    format_food_analysis,
    format_meal_suggestions,
    format_plan,
    format_today_summary,
    format_week_summary,
    format_weight_logged,
)
from .halavi import get_halavi_status
from .localization import message, prompt
from .logging_config import configure_logging
from .onboarding import OnboardingDraft, OnboardingStep, apply_answer, first_step
from .open_food_facts import OpenFoodFactsClient
from .openai_service import OpenAIService
from .plan_formula import check_weight_divergence
from .reminders import ReminderScheduler, reminder_rows
from .repository import SupabaseRepository
from .runtime_state import PendingMeal, RuntimeState

logger = logging.getLogger(__name__)

AI_QUOTA_MESSAGE = (
    "שירות ה-AI אינו זמין כרגע (חריגה ממכסה). "
    "בדוק את חיוב OpenAI ונסה שוב."
)


@dataclass
class Services:
    settings: Settings
    repo: SupabaseRepository
    ai: OpenAIService
    food_data: OpenFoodFactsClient
    reminders: ReminderScheduler
    state: RuntimeState


def main() -> None:
    settings = Settings.from_env()
    configure_logging(settings.log_level)
    logger.info(
        "Starting calorie tracker bot | timezone=%s | openai_model=%s | high_accuracy_model=%s | log_level=%s",
        settings.app_timezone,
        settings.openai_model,
        settings.openai_high_accuracy_model,
        settings.log_level.upper(),
    )
    settings.validate_runtime()
    logger.info("Runtime settings validated")
    services = Services(
        settings=settings,
        repo=SupabaseRepository(settings.supabase_url, settings.supabase_service_role_key),
        ai=OpenAIService(
            api_key=settings.openai_api_key,
            model=settings.openai_model,
            high_accuracy_model=settings.openai_high_accuracy_model,
        ),
        food_data=OpenFoodFactsClient(
            user_agent=settings.open_food_facts_user_agent,
            base_url=settings.open_food_facts_base_url,
        ),
        reminders=ReminderScheduler(settings.app_timezone),
        state=RuntimeState(),
    )
    logger.info("Services initialized")

    telegram_request = HTTPXRequest(
        connect_timeout=30,
        read_timeout=60,
        write_timeout=60,
        pool_timeout=30,
        media_write_timeout=120,
    )
    telegram_polling_request = HTTPXRequest(
        connect_timeout=30,
        read_timeout=90,
        write_timeout=60,
        pool_timeout=30,
    )
    application = (
        Application.builder()
        .token(settings.telegram_bot_token)
        .request(telegram_request)
        .get_updates_request(telegram_polling_request)
        .post_init(_post_init)
        .post_shutdown(_post_shutdown)
        .build()
    )
    application.bot_data["services"] = services
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler(["plan_food", "planfood"], plan_food))
    application.add_handler(CommandHandler("halavi", halavi))
    application.add_handler(CommandHandler("today", today_command))
    application.add_handler(CommandHandler("week", week_command))
    application.add_handler(CommandHandler("stats", stats_command))
    application.add_handler(CommandHandler("weight", weight_command))
    application.add_handler(CommandHandler("log", log_command))
    application.add_handler(CommandHandler("edit", edit_command))
    application.add_handler(CommandHandler("delete", delete_command))
    application.add_handler(CommandHandler(["reset", "reset_plan"], reset_plan_command))
    application.add_handler(CommandHandler("admin", admin_command))
    application.add_handler(CommandHandler("questions", questions_command))
    application.add_handler(CommandHandler("exit_view", exit_view_command))
    application.add_handler(CommandHandler("test_reminders", test_reminders_command))
    application.add_handler(CallbackQueryHandler(handle_callback))
    application.add_handler(MessageHandler(filters.PHOTO | filters.Document.IMAGE, handle_photo))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    application.add_handler(MessageHandler(filters.TEXT, handle_text))
    application.add_error_handler(error_handler)
    logger.info("Telegram handlers registered")

    application.run_polling(allowed_updates=Update.ALL_TYPES, bootstrap_retries=5)


async def _post_init(application: Application) -> None:
    logger.info("Telegram application initialized; starting reminder scheduler")
    services = _services_from_application(application)
    services.reminders.set_send_message(application.bot.send_message)
    services.reminders.set_state(services.state)
    services.reminders.start()
    users = services.repo.get_users_for_reminder_restore()
    logger.info("Restoring reminders at boot | user_count=%s", len(users))
    for telegram_id, abs_enabled in users:
        services.reminders.schedule_for_user(telegram_id, abs_enabled)
    logger.info("Boot-time reminder restore complete | user_count=%s", len(users))


async def _post_shutdown(application: Application) -> None:
    logger.info("Telegram application shutting down; stopping reminder scheduler")
    _services_from_application(application).reminders.shutdown()


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    error = context.error
    if error:
        logger.error(
            "Unhandled bot error | error_type=%s | error=%s",
            type(error).__name__,
            error,
            exc_info=(type(error), error, error.__traceback__),
        )
    else:
        logger.error("Unhandled bot error with no exception object")
    if update is None or not isinstance(update, Update) or not update.effective_message:
        return

    if _is_openai_quota_error(context.error):
        await update.effective_message.reply_text(AI_QUOTA_MESSAGE)
        return

    await update.effective_message.reply_text(
        "משהו השתבש. נסה שוב בעוד רגע."
    )


# ── Commands ─────────────────────────────────────────────────────────────────

_BOT_PASSWORD = "אלעד המלך"


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = _services(context)
    telegram_id = _telegram_id(update)
    logger.info("Command /start received | telegram_id=%s", telegram_id)
    row = services.repo.get_user_by_telegram_id(telegram_id)
    if row and services.repo.get_active_plan(row["id"]):
        logger.info("Existing onboarded user welcomed | telegram_id=%s | user_id=%s", telegram_id, row["id"])
        await update.effective_message.reply_text(message("welcome_back"))
        return

    if not row:
        services.state.pending_password.add(telegram_id)
        logger.info("New user — password gate | telegram_id=%s", telegram_id)
        await update.effective_message.reply_text(message("password_prompt"))
        return

    draft = OnboardingDraft(telegram_id=str(telegram_id))
    services.state.onboarding_drafts[telegram_id] = draft
    services.state.onboarding_steps[telegram_id] = first_step()
    logger.info("Onboarding started | telegram_id=%s | step=%s", telegram_id, first_step().value)
    await update.effective_message.reply_text(
        message("welcome_new") + "\n\n" + prompt(first_step(), draft=draft)
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.info("Command /help received | telegram_id=%s", _telegram_id(update))
    await update.effective_message.reply_text(message("help"))


async def today_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = _services(context)
    telegram_id = _telegram_id(update)
    logger.info("Command /today received | telegram_id=%s", telegram_id)
    target_id = _resolve_target_id(services, telegram_id)
    loaded = _load_profile_and_plan(services, target_id)
    if not loaded:
        await update.effective_message.reply_text(_missing_profile_or_plan_message(services, target_id))
        return
    user_row, profile, plan = loaded
    banner = _view_banner(services, telegram_id, target_id, user_row)
    tz = ZoneInfo(services.settings.app_timezone)
    now = datetime.now(tz)
    start_of_day = datetime(now.year, now.month, now.day, tzinfo=tz)
    end_of_day = start_of_day + timedelta(days=1)
    totals = services.repo.daily_macro_totals(
        user_row["id"],
        start_of_day.isoformat(),
        end_of_day.isoformat(),
    )
    meals = services.repo.foods_between(
        user_row["id"],
        start_of_day.isoformat(),
        end_of_day.isoformat(),
    )
    if not meals:
        await update.effective_message.reply_text(banner + message("today_no_meals"))
        return
    await update.effective_message.reply_text(banner + format_today_summary(totals, plan, meals, now=now))


async def week_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = _services(context)
    telegram_id = _telegram_id(update)
    logger.info("Command /week received | telegram_id=%s", telegram_id)
    target_id = _resolve_target_id(services, telegram_id)
    loaded = _load_profile_and_plan(services, target_id)
    if not loaded:
        await update.effective_message.reply_text(_missing_profile_or_plan_message(services, target_id))
        return
    user_row, profile, plan = loaded
    banner = _view_banner(services, telegram_id, target_id, user_row)
    weekly = services.repo.weekly_summary(user_row["id"], services.settings.app_timezone)
    has_any = any(d.get("meals", 0) > 0 for d in weekly)
    if not has_any:
        await update.effective_message.reply_text(banner + message("week_no_data"))
        return
    day_buttons = [
        InlineKeyboardButton(_short_day_label(d["date"]), callback_data=f"stats_day_{d['date']}")
        for d in weekly if d.get("meals", 0) > 0
    ]
    reply_markup = InlineKeyboardMarkup([day_buttons[i:i+4] for i in range(0, len(day_buttons), 4)]) if day_buttons else None
    await update.effective_message.reply_text(banner + format_week_summary(weekly, plan), reply_markup=reply_markup)


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = _services(context)
    telegram_id = _telegram_id(update)
    logger.info("Command /stats received | telegram_id=%s", telegram_id)
    target_id = _resolve_target_id(services, telegram_id)
    loaded = _load_profile_and_plan(services, target_id)
    if not loaded:
        await update.effective_message.reply_text(_missing_profile_or_plan_message(services, target_id))
        return
    user_row, profile, plan = loaded
    banner = _view_banner(services, telegram_id, target_id, user_row)
    stats = services.repo.all_time_stats(user_row["id"], services.settings.app_timezone)
    if not stats.get("has_data"):
        await update.effective_message.reply_text(banner + message("stats_no_data"))
        return
    await update.effective_message.reply_text(banner + format_all_time_stats(stats, plan))


async def weight_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = _services(context)
    telegram_id = _telegram_id(update)
    logger.info("Command /weight received | telegram_id=%s", telegram_id)
    row = services.repo.get_user_by_telegram_id(telegram_id)
    if not row:
        await update.effective_message.reply_text(message("need_onboarding"))
        return
    args = context.args or []
    if args:
        raw = args[0].replace(",", ".")
        try:
            weight_kg = float(raw)
        except ValueError:
            await update.effective_message.reply_text(message("weight_entry_prompt"))
            services.state.pending_weight_entry.add(telegram_id)
            return
        await _save_weight(update, services, row, weight_kg)
    else:
        services.state.pending_weight_entry.add(telegram_id)
        await update.effective_message.reply_text(message("weight_entry_prompt"))


async def halavi(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = _services(context)
    telegram_id = _telegram_id(update)
    logger.info("Command /halavi received | telegram_id=%s", telegram_id)
    row = services.repo.get_user_by_telegram_id(telegram_id)
    if not row:
        logger.info("/halavi rejected before onboarding | telegram_id=%s", telegram_id)
        await update.effective_message.reply_text(message("need_onboarding"))
        return
    latest = services.repo.latest_meat_meal_at(row["id"])
    status = get_halavi_status(latest, datetime.now(ZoneInfo(services.settings.app_timezone)))
    logger.info(
        "Halavi status calculated | telegram_id=%s | user_id=%s | can_eat_dairy=%s",
        telegram_id,
        row["id"],
        status.can_eat_dairy,
    )
    await update.effective_message.reply_text(status.message)


async def log_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = _services(context)
    telegram_id = _telegram_id(update)
    logger.info("Command /log received | telegram_id=%s", telegram_id)
    loaded = _load_profile_and_plan(services, telegram_id)
    if not loaded:
        await update.effective_message.reply_text(_missing_profile_or_plan_message(services, telegram_id))
        return
    user_row, profile, plan = loaded
    args = context.args or []
    text = " ".join(args).strip()
    if text:
        await _process_text_meal(update, services, telegram_id, user_row, profile, plan, text)
    else:
        services.state.pending_text_meal.add(telegram_id)
        await update.effective_message.reply_text(message("log_prompt"))


async def edit_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = _services(context)
    telegram_id = _telegram_id(update)
    logger.info("Command /edit received | telegram_id=%s", telegram_id)
    loaded = _load_profile_and_plan(services, telegram_id)
    if not loaded:
        await update.effective_message.reply_text(_missing_profile_or_plan_message(services, telegram_id))
        return
    user_row, profile, plan = loaded
    meals = services.repo.recent_foods(user_row["id"], limit=10)
    if not meals:
        await update.effective_message.reply_text(message("no_meal_to_edit"))
        return
    if len(meals) == 1:
        await _do_edit_meal(update.effective_message, services, telegram_id, meals[0])
        return
    services.state.pending_edit_list[telegram_id] = [m["id"] for m in meals]
    logger.info("Edit meal picker shown | telegram_id=%s | count=%s", telegram_id, len(meals))
    await update.effective_message.reply_text(
        "בחר ארוחה לעריכה:",
        reply_markup=_make_meal_selection_keyboard(meals, "edit_sel"),
    )


async def delete_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = _services(context)
    telegram_id = _telegram_id(update)
    logger.info("Command /delete received | telegram_id=%s", telegram_id)
    row = services.repo.get_user_by_telegram_id(telegram_id)
    if not row:
        await update.effective_message.reply_text(message("need_onboarding"))
        return
    meals = services.repo.recent_foods(row["id"], limit=10)
    if not meals:
        await update.effective_message.reply_text(message("no_meal_to_delete"))
        return
    if len(meals) == 1:
        await _do_delete_confirm(update.effective_message, services, telegram_id, meals[0])
        return
    services.state.pending_delete_list[telegram_id] = [m["id"] for m in meals]
    logger.info("Delete meal picker shown | telegram_id=%s | count=%s", telegram_id, len(meals))
    await update.effective_message.reply_text(
        "בחר ארוחה למחיקה:",
        reply_markup=_make_meal_selection_keyboard(meals, "del_sel"),
    )


async def reset_plan_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = _services(context)
    telegram_id = _telegram_id(update)
    logger.info("Command /reset received | telegram_id=%s", telegram_id)
    loaded = _load_profile(services, telegram_id)
    if not loaded:
        await update.effective_message.reply_text(message("need_onboarding"))
        return
    await update.effective_message.reply_text(
        message("reset_plan_warning"),
        reply_markup=_make_reset_keyboard(),
    )


async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = _services(context)
    telegram_id = _telegram_id(update)
    logger.info("Command /admin received | telegram_id=%s", telegram_id)
    if not _is_admin(services, telegram_id):
        logger.info("/admin rejected — not admin | telegram_id=%s", telegram_id)
        await update.effective_message.reply_text(message("admin_only"))
        return
    users = services.repo.list_users()
    if not users:
        await update.effective_message.reply_text(message("admin_no_users"))
        return
    await update.effective_message.reply_text(
        message("admin_menu_title"),
        reply_markup=_make_admin_keyboard(users),
    )


async def questions_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = _services(context)
    telegram_id = _telegram_id(update)
    logger.info("Command /questions received | telegram_id=%s", telegram_id)
    if not _is_admin(services, telegram_id):
        await update.effective_message.reply_text(message("admin_only"))
        return
    target_id = _resolve_target_id(services, telegram_id)
    target_row = services.repo.get_user_by_telegram_id(target_id)
    name = (target_row or {}).get("name") or str(target_id)
    history = services.state.chat_histories.get(target_id, [])
    if not history:
        await update.effective_message.reply_text(message("questions_none").format(name=name))
        return
    lines = []
    for turn in history:
        role = "👤" if turn.get("role") == "user" else "🤖"
        lines.append(f"{role} {turn.get('content', '')}")
    await update.effective_message.reply_text(
        message("questions_header").format(name=name) + "\n".join(lines)
    )


async def exit_view_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = _services(context)
    telegram_id = _telegram_id(update)
    logger.info("Command /exit_view received | telegram_id=%s", telegram_id)
    existed = services.state.admin_view_target.pop(telegram_id, None) is not None
    await update.effective_message.reply_text(
        message("admin_view_exited") if existed else message("admin_not_viewing")
    )


async def test_reminders_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    from .reminders import ABS_REMINDERS, AI_REMINDERS, REGULAR_REMINDERS, WEIGHT_REMINDERS, _ABS_KEYBOARD
    services = _services(context)
    telegram_id = _telegram_id(update)
    logger.info("Command /test_reminders received | telegram_id=%s", telegram_id)
    profile_data = _load_profile(services, telegram_id)
    abs_enabled = profile_data[1].abs_reminder_enabled if profile_data else False
    templates = [*REGULAR_REMINDERS, *AI_REMINDERS, *WEIGHT_REMINDERS]
    if abs_enabled:
        templates.extend(ABS_REMINDERS)
    await update.effective_message.reply_text(f"🧪 Firing {len(templates)} reminders now...")
    for template in templates:
        kwargs: dict[str, Any] = {"text": f"[{template.reminder_type}] {template.text}"}
        if template.reminder_type.startswith("abs_"):
            kwargs["reply_markup"] = _ABS_KEYBOARD
        await update.effective_message.reply_text(**kwargs)
    logger.info("Test reminders sent | telegram_id=%s | count=%s", telegram_id, len(templates))


# ── Callback queries (inline keyboard buttons) ───────────────────────────────

async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    services = _services(context)
    telegram_id = _telegram_id(update)
    data = query.data or ""
    logger.info("Callback query received | telegram_id=%s | data=%s", telegram_id, data)

    if data == "plan_accept":
        await _dismiss_keyboard(query)
        await _process_plan_accept(query.message, services, telegram_id)

    elif data == "plan_change":
        await _dismiss_keyboard(query)
        await query.message.reply_text(message("plan_change_prompt"))

    elif data == "meal_accept":
        await _dismiss_keyboard(query)
        await _process_meal_accept(query.message, services, telegram_id)

    elif data == "meal_correct":
        await _dismiss_keyboard(query)
        pending = services.state.pending_meals.get(telegram_id)
        if pending:
            current_summary = f"נוכחי: {pending.analysis.name} | {pending.analysis.calories:g} קק״ל\n\n"
        else:
            current_summary = ""
        await query.message.reply_text(f"{current_summary}{message('meal_correct_prompt')}")

    elif data == "meal_delete_confirm":
        await _dismiss_keyboard(query)
        food_id = services.state.pending_delete.pop(telegram_id, None)
        if food_id:
            services.repo.delete_food(food_id)
            logger.info("Meal deleted via callback | telegram_id=%s | food_id=%s", telegram_id, food_id)
        await query.message.reply_text(message("meal_deleted"))

    elif data == "meal_cancel":
        await _dismiss_keyboard(query)
        services.state.pending_meals.pop(telegram_id, None)
        services.state.pending_photo_groups.pop(telegram_id, None)
        services.state.pending_meal_dates.pop(telegram_id, None)
        logger.info("Meal cancelled | telegram_id=%s", telegram_id)
        await query.message.reply_text("הארוחה בוטלה ולא נשמרה.")

    elif data == "meal_date_picker":
        if telegram_id not in services.state.pending_meals:
            return
        await query.edit_message_reply_markup(reply_markup=_make_date_picker_keyboard())

    elif data == "meal_date_cancel":
        if telegram_id not in services.state.pending_meals:
            return
        await query.edit_message_reply_markup(reply_markup=_make_meal_keyboard())

    elif data in ("meal_date_1", "meal_date_2", "meal_date_3"):
        if telegram_id not in services.state.pending_meals:
            return
        days_back = int(data.split("_")[-1])
        tz = ZoneInfo(services.settings.app_timezone)
        now = datetime.now(tz)
        target = datetime(now.year, now.month, now.day, 12, 0, 0, tzinfo=tz) - timedelta(days=days_back)
        services.state.pending_meal_dates[telegram_id] = target
        label = {1: "אתמול", 2: "לפני יומיים", 3: "לפני 3 ימים"}[days_back]
        logger.info("Meal date override set | telegram_id=%s | days_back=%s | target=%s", telegram_id, days_back, target.date())
        await query.edit_message_reply_markup(reply_markup=_make_meal_keyboard())
        await query.message.reply_text(f"📅 תאריך שונה ל{label} ({target.strftime('%d/%m/%Y')}) ✅\nעכשיו לחץ שמור ארוחה.")

    elif data == "meal_delete_cancel":
        await _dismiss_keyboard(query)
        services.state.pending_delete.pop(telegram_id, None)

    elif data == "reset_plan_confirm":
        await _dismiss_keyboard(query)
        await _process_reset_plan(query.message, services, telegram_id)

    elif data == "reset_plan_cancel":
        await _dismiss_keyboard(query)

    elif data == "abs_done":
        await _dismiss_keyboard(query)
        services.state.abs_done_today[telegram_id] = date.today()
        logger.info("Abs done marked for today | telegram_id=%s", telegram_id)
        await query.message.reply_text("💪 כל הכבוד! לא יהיו יותר תזכורות בטן להיום.")

    elif data == "abs_later":
        await _dismiss_keyboard(query)
        services.reminders.schedule_abs_later(telegram_id, delay_minutes=45)
        logger.info("Abs later requested | telegram_id=%s", telegram_id)
        await query.message.reply_text("⏰ בסדר, אזכיר לך בעוד 45 דקות 👍")

    elif data in ("suggestion_pick_0", "suggestion_pick_1", "suggestion_pick_2"):
        await _dismiss_keyboard(query)
        suggestion = services.state.pending_suggestion_feedback.pop(telegram_id, None)
        if suggestion:
            idx = int(data.split("_")[-1])
            services.repo.save_meal_suggestion_feedback(
                user_id=suggestion["user_id"],
                suggestion_id=suggestion["id"],
                feedback_text=f"בחר אפשרות {idx + 1}",
                selected_option_index=idx,
            )
            logger.info("Suggestion picked | telegram_id=%s | index=%s", telegram_id, idx)
        await query.message.reply_text(message("suggestion_saved"))

    elif data == "suggestion_feedback":
        await _dismiss_keyboard(query)
        if telegram_id not in services.state.pending_suggestion_feedback:
            return
        await query.message.reply_text("מה לא מצא חן בעיניך? אכתוב הצעות חדשות בהתאם 📝")

    elif data == "suggestion_regenerate":
        await _dismiss_keyboard(query)
        suggestion = services.state.pending_suggestion_feedback.pop(telegram_id, None)
        if suggestion:
            services.repo.save_meal_suggestion_feedback(
                user_id=suggestion["user_id"],
                suggestion_id=suggestion["id"],
                feedback_text="ביקש הצעות חדשות",
                selected_option_index=None,
            )
        await _generate_and_send_suggestions(query.message, services, telegram_id)

    elif data == "suggestion_dismiss":
        await _dismiss_keyboard(query)
        services.state.pending_suggestion_feedback.pop(telegram_id, None)

    elif data.startswith("stats_day_"):
        date_str = data[len("stats_day_"):]
        target_id = _resolve_target_id(services, telegram_id)
        loaded = _load_profile_and_plan(services, target_id)
        if not loaded:
            await query.message.reply_text(_missing_profile_or_plan_message(services, target_id))
            return
        user_row, profile, plan = loaded
        banner = _view_banner(services, telegram_id, target_id, user_row)
        tz = ZoneInfo(services.settings.app_timezone)
        target_date = date.fromisoformat(date_str)
        day_start = datetime(target_date.year, target_date.month, target_date.day, tzinfo=tz)
        day_end = day_start + timedelta(days=1)
        totals = services.repo.daily_macro_totals(user_row["id"], day_start.isoformat(), day_end.isoformat())
        meals = services.repo.foods_between(user_row["id"], day_start.isoformat(), day_end.isoformat())
        label = _short_day_label(date_str)
        await query.message.reply_text(banner + format_day_detail(label, totals, plan, meals, tz=tz))

    elif data.startswith("admin_pick_"):
        await _dismiss_keyboard(query)
        if not _is_admin(services, telegram_id):
            await query.message.reply_text(message("admin_only"))
            return
        target_id = int(data[len("admin_pick_"):])
        target_row = services.repo.get_user_by_telegram_id(target_id)
        if not target_row:
            await query.message.reply_text(message("admin_no_users"))
            return
        services.state.admin_view_target[telegram_id] = target_id
        logger.info("Admin view target set | admin=%s | target=%s", telegram_id, target_id)
        await query.message.reply_text(
            message("admin_now_viewing").format(name=target_row.get("name") or str(target_id))
        )

    elif data == "admin_exit":
        await _dismiss_keyboard(query)
        existed = services.state.admin_view_target.pop(telegram_id, None) is not None
        logger.info("Admin view exited via button | admin=%s | was_viewing=%s", telegram_id, existed)
        await query.message.reply_text(
            message("admin_view_exited") if existed else message("admin_not_viewing")
        )

    elif data.startswith("edit_sel_"):
        await _dismiss_keyboard(query)
        idx = int(data.split("_")[-1])
        food_ids = services.state.pending_edit_list.pop(telegram_id, [])
        if not food_ids or idx >= len(food_ids):
            await query.message.reply_text("ארוחה לא נמצאה.")
            return
        food = services.repo.get_food_by_id(food_ids[idx])
        if not food:
            await query.message.reply_text("ארוחה לא נמצאה.")
            return
        logger.info("Edit meal selected | telegram_id=%s | food_id=%s", telegram_id, food_ids[idx])
        await _do_edit_meal(query.message, services, telegram_id, food)

    elif data.startswith("del_sel_"):
        await _dismiss_keyboard(query)
        idx = int(data.split("_")[-1])
        food_ids = services.state.pending_delete_list.pop(telegram_id, [])
        if not food_ids or idx >= len(food_ids):
            await query.message.reply_text("ארוחה לא נמצאה.")
            return
        food = services.repo.get_food_by_id(food_ids[idx])
        if not food:
            await query.message.reply_text("ארוחה לא נמצאה.")
            return
        logger.info("Delete meal selected | telegram_id=%s | food_id=%s", telegram_id, food_ids[idx])
        await _do_delete_confirm(query.message, services, telegram_id, food)

    elif data == "photo_add_more":
        pending = services.state.pending_meals.get(telegram_id)
        if not pending:
            return
        accumulated: list[tuple[bytes, str, str]] = []
        if pending.image_bytes:
            accumulated.append((pending.image_bytes, pending.mime_type, pending.telegram_file_id))
        services.state.pending_photo_groups[telegram_id] = accumulated
        services.state.pending_meals.pop(telegram_id, None)
        await _dismiss_keyboard(query)
        await query.message.reply_text(message("photo_add_more_prompt"))


# ── Photo handler ────────────────────────────────────────────────────────────

async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = _services(context)
    telegram_id = _telegram_id(update)
    logger.info("Photo received | telegram_id=%s", telegram_id)

    if telegram_id in services.state.pending_photo_groups:
        await _handle_photo_multi_add(update, context, services, telegram_id)
        return

    loaded = _load_profile_and_plan(services, telegram_id)
    if not loaded:
        logger.info("Photo rejected before profile/plan ready | telegram_id=%s", telegram_id)
        await update.effective_message.reply_text(_missing_profile_or_plan_message(services, telegram_id))
        return
    user_row, profile, plan = loaded

    await update.effective_message.reply_text(message("photo_processing"))
    file_id = _photo_file_id(update)
    logger.info("Downloading Telegram image | telegram_id=%s | file_id=%s", telegram_id, _short_id(file_id))
    telegram_file = await context.bot.get_file(file_id)
    image_bytes = bytes(await telegram_file.download_as_bytearray())
    mime_type = "image/jpeg"
    logger.info("Telegram image downloaded | telegram_id=%s | bytes=%s", telegram_id, len(image_bytes))

    tz = ZoneInfo(services.settings.app_timezone)
    now = datetime.now(tz)
    start_of_day = datetime(now.year, now.month, now.day, tzinfo=tz)
    end_of_day = start_of_day + timedelta(days=1)
    today_totals = services.repo.daily_macro_totals(
        user_row["id"],
        start_of_day.isoformat(),
        end_of_day.isoformat(),
    )
    recent_meals = services.repo.recent_foods(user_row["id"], limit=3)

    identification = await services.ai.identify_meal(image_bytes, mime_type, profile, plan)
    logger.info(
        "Meal identified | telegram_id=%s | items=%s | search_terms=%s",
        telegram_id,
        len(identification.visible_items),
        len(identification.search_terms),
    )
    matches = await _lookup_food_matches(services, identification.search_terms)
    logger.info("Open Food Facts enrichment done | telegram_id=%s | matches=%s", telegram_id, len(matches))
    analysis = await services.ai.analyze_meal(
        identification=identification,
        open_food_facts_matches=matches,
        profile=profile,
        plan=plan,
        now=now,
        today_totals=today_totals,
        recent_meals=recent_meals,
    )
    services.state.pending_meals[telegram_id] = PendingMeal(
        identification=identification,
        analysis=analysis,
        open_food_facts_matches=matches,
        telegram_file_id=file_id,
        image_bytes=image_bytes,
        mime_type=mime_type,
    )
    logger.info(
        "Meal analysis ready for confirmation | telegram_id=%s | calories=%s | source=%s | confidence=%.2f",
        telegram_id,
        analysis.calories,
        analysis.nutrition_source.value,
        analysis.confidence,
    )
    await update.effective_message.reply_text(
        f"{format_food_analysis(analysis)}\n\n{message('analysis_review')}",
        reply_markup=_make_meal_keyboard(),
    )


# ── Text handler ─────────────────────────────────────────────────────────────

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = _services(context)
    telegram_id = _telegram_id(update)
    text = (update.effective_message.text or "").strip()
    logger.info(
        "Text message received | telegram_id=%s | length=%s | state=%s",
        telegram_id,
        len(text),
        _state_name(services, telegram_id),
    )

    if telegram_id in services.state.pending_password:
        if text == _BOT_PASSWORD:
            services.state.pending_password.discard(telegram_id)
            logger.info("Password accepted — starting onboarding | telegram_id=%s", telegram_id)
            draft = OnboardingDraft(telegram_id=str(telegram_id))
            services.state.onboarding_drafts[telegram_id] = draft
            services.state.onboarding_steps[telegram_id] = first_step()
            await update.effective_message.reply_text(
                message("welcome_new") + "\n\n" + prompt(first_step(), draft=draft)
            )
        else:
            logger.info("Password rejected | telegram_id=%s", telegram_id)
            await update.effective_message.reply_text(message("password_wrong"))
        return

    if text.lower().startswith("/plan-food"):
        logger.info("Routing /plan-food alias | telegram_id=%s", telegram_id)
        await plan_food(update, context)
        return
    if text.lower().startswith("/halavi"):
        logger.info("Routing /halavi text alias | telegram_id=%s", telegram_id)
        await halavi(update, context)
        return

    if telegram_id in services.state.pending_text_meal:
        services.state.pending_text_meal.discard(telegram_id)
        logger.info("Routing text to text meal logging | telegram_id=%s", telegram_id)
        await _handle_text_meal(update, services, telegram_id, text)
        return

    if telegram_id in services.state.pending_weight_entry:
        raw = text.replace(",", ".")
        try:
            weight_kg = float(raw)
        except ValueError:
            await update.effective_message.reply_text(message("weight_entry_prompt"))
            return
        if not 25 <= weight_kg <= 400:
            await update.effective_message.reply_text(message("weight_entry_prompt"))
            return
        services.state.pending_weight_entry.discard(telegram_id)
        row = services.repo.get_user_by_telegram_id(telegram_id)
        if not row:
            await update.effective_message.reply_text(message("need_onboarding"))
            return
        await _save_weight(update, services, row, weight_kg)
        return

    if telegram_id in services.state.onboarding_steps:
        logger.info("Routing text to onboarding | telegram_id=%s", telegram_id)
        await _handle_onboarding_text(update, services, telegram_id, text)
        return

    if telegram_id in services.state.pending_plans:
        logger.info("Routing text to plan review | telegram_id=%s", telegram_id)
        await _handle_plan_review_text(update, services, telegram_id, text)
        return

    if telegram_id in services.state.pending_meals:
        logger.info("Routing text to meal review | telegram_id=%s", telegram_id)
        await _handle_meal_review_text(update, services, telegram_id, text)
        return

    if telegram_id in services.state.pending_suggestion_feedback:
        logger.info("Routing text to suggestion freeform feedback | telegram_id=%s", telegram_id)
        await _handle_suggestion_freeform_feedback(update, services, telegram_id, text)
        return

    row = services.repo.get_user_by_telegram_id(telegram_id)
    if not row:
        await update.effective_message.reply_text(message("intro_no_profile"))
        return
    plan_row = services.repo.get_active_plan(row["id"])
    if not plan_row:
        await update.effective_message.reply_text(message("intro_no_plan"))
        return
    profile = services.repo.user_profile_from_row(row)
    plan = services.repo.plan_from_row(plan_row)
    tz = ZoneInfo(services.settings.app_timezone)
    now = datetime.now(tz)
    start_of_day = datetime(now.year, now.month, now.day, tzinfo=tz)
    end_of_day = start_of_day + timedelta(days=1)
    today_totals = services.repo.daily_macro_totals(row["id"], start_of_day.isoformat(), end_of_day.isoformat())
    history = services.state.chat_histories.get(telegram_id, [])
    intent = await services.ai.classify_and_respond(text, profile, plan, today_totals, history)
    if intent.intent == "food_log":
        await _process_text_meal(update, services, telegram_id, row, profile, plan, text, identification=intent.food_identification)
    else:
        chat_history = services.state.chat_histories.setdefault(telegram_id, [])
        chat_history.append({"role": "user", "content": text})
        chat_history.append({"role": "assistant", "content": intent.reply})
        if len(chat_history) > 6:
            services.state.chat_histories[telegram_id] = chat_history[-6:]
        await update.effective_message.reply_text(intent.reply)


# ── Plan food ────────────────────────────────────────────────────────────────

async def plan_food(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = _services(context)
    telegram_id = _telegram_id(update)
    logger.info("Command /plan_food received | telegram_id=%s", telegram_id)
    loaded = _load_profile_and_plan(services, telegram_id)
    if not loaded:
        logger.info("/plan_food rejected before profile/plan ready | telegram_id=%s", telegram_id)
        await update.effective_message.reply_text(_missing_profile_or_plan_message(services, telegram_id))
        return
    user_row, profile, plan = loaded
    tz = ZoneInfo(services.settings.app_timezone)
    now = datetime.now(tz)
    start = datetime.combine(now.date(), time.min, tzinfo=tz)
    end = start + timedelta(days=1)
    today_foods = services.repo.foods_between(user_row["id"], start.isoformat(), end.isoformat())
    feedback = services.repo.recent_suggestion_feedback(user_row["id"])
    recent_history = services.repo.recent_foods(user_row["id"], limit=20)
    logger.info(
        "Generating meal suggestions | telegram_id=%s | user_id=%s | today_foods=%s | feedback_rows=%s | history=%s",
        telegram_id,
        user_row["id"],
        len(today_foods),
        len(feedback),
        len(recent_history),
    )

    response = await services.ai.suggest_meals(profile, plan, today_foods, feedback, now, recent_history)
    suggestion = services.repo.save_meal_suggestion(
        user_id=user_row["id"],
        options=[option.model_dump(mode="json") for option in response.options],
        context={"now": now.isoformat(), "today_food_count": len(today_foods)},
    )
    services.state.pending_suggestion_feedback[telegram_id] = {
        "id": suggestion["id"],
        "user_id": user_row["id"],
        "options": response.options,
    }
    logger.info(
        "Meal suggestions sent | telegram_id=%s | suggestion_id=%s | options=%s",
        telegram_id,
        suggestion["id"],
        len(response.options),
    )
    await update.effective_message.reply_text(
        f"{message('plan_food_intro')}\n\n{format_meal_suggestions(response)}",
        reply_markup=_make_suggestion_keyboard(),
    )


# ── Onboarding flow ──────────────────────────────────────────────────────────

async def _handle_onboarding_text(
    update: Update,
    services: Services,
    telegram_id: int,
    text: str,
) -> None:
    draft = services.state.onboarding_drafts[telegram_id]
    step = services.state.onboarding_steps[telegram_id]
    logger.info("Onboarding answer received | telegram_id=%s | step=%s", telegram_id, step.value)
    try:
        next_step_val = apply_answer(draft, step, text)
    except ValueError as exc:
        logger.info(
            "Onboarding validation failed | telegram_id=%s | step=%s | error=%s",
            telegram_id,
            step.value,
            exc,
        )
        await update.effective_message.reply_text(str(exc))
        return

    if next_step_val != OnboardingStep.COMPLETE:
        services.state.onboarding_steps[telegram_id] = next_step_val
        logger.info("Onboarding advanced | telegram_id=%s | next_step=%s", telegram_id, next_step_val.value)
        await update.effective_message.reply_text(prompt(next_step_val, draft))
        return

    profile = draft.to_profile()
    logger.info(
        "Onboarding complete; generating plan | telegram_id=%s | language=%s | goal_type=%s | trainings=%s",
        telegram_id,
        profile.language.value,
        profile.goal_type.value,
        profile.trainings_per_week,
    )
    await update.effective_message.reply_text(message("building_plan"))
    try:
        plan = await services.ai.generate_plan(profile)
    except Exception as exc:
        if _is_openai_quota_error(exc):
            await update.effective_message.reply_text(AI_QUOTA_MESSAGE)
            return
        raise

    user_row = services.repo.upsert_user(profile)
    services.state.onboarding_drafts.pop(telegram_id, None)
    services.state.onboarding_steps.pop(telegram_id, None)
    services.state.pending_plans[telegram_id] = plan
    logger.info(
        "Plan generated and awaiting review | telegram_id=%s | user_id=%s | calories=%s",
        telegram_id,
        user_row["id"],
        plan.daily_calories,
    )
    await update.effective_message.reply_text(
        f"{format_plan(plan)}\n\n{message('plan_review')}",
        reply_markup=_make_plan_keyboard(),
    )


async def _handle_plan_review_text(
    update: Update,
    services: Services,
    telegram_id: int,
    text: str,
) -> None:
    loaded = _load_profile(services, telegram_id)
    if not loaded:
        await update.effective_message.reply_text(message("need_onboarding"))
        return
    user_row, profile = loaded

    if _is_accept(text):
        await _process_plan_accept(update.effective_message, services, telegram_id)
        return

    current_plan = services.state.pending_plans[telegram_id]
    logger.info("Plan change requested | telegram_id=%s | request_length=%s", telegram_id, len(text))
    revision = await services.ai.revise_plan(profile, current_plan, text)
    services.state.pending_plans[telegram_id] = revision.revised_plan
    logger.info(
        "Plan revision returned | telegram_id=%s | accepted=%s | calories=%s",
        telegram_id,
        revision.accepted,
        revision.revised_plan.daily_calories,
    )
    prefix = "" if revision.accepted else f"{revision.rejection_reason}\n\n"
    await update.effective_message.reply_text(
        f"{prefix}{format_plan(revision.revised_plan)}\n\n{message('plan_review')}",
        reply_markup=_make_plan_keyboard(),
    )


async def _handle_meal_review_text(
    update: Update,
    services: Services,
    telegram_id: int,
    text: str,
) -> None:
    loaded = _load_profile_and_plan(services, telegram_id)
    if not loaded:
        await update.effective_message.reply_text(_missing_profile_or_plan_message(services, telegram_id))
        return
    user_row, profile, plan = loaded
    pending = services.state.pending_meals[telegram_id]

    if _is_accept(text):
        await _process_meal_accept(update.effective_message, services, telegram_id)
        return

    logger.info("Meal correction received | telegram_id=%s | correction_length=%s", telegram_id, len(text))
    tz = ZoneInfo(services.settings.app_timezone)
    now = datetime.now(tz)
    start_of_day = datetime(now.year, now.month, now.day, tzinfo=tz)
    end_of_day = start_of_day + timedelta(days=1)
    today_totals = services.repo.daily_macro_totals(
        user_row["id"],
        start_of_day.isoformat(),
        end_of_day.isoformat(),
    )
    updated = await services.ai.analyze_meal(
        identification=pending.identification,
        open_food_facts_matches=pending.open_food_facts_matches,
        profile=profile,
        plan=plan,
        user_remarks=text,
        now=now,
        today_totals=today_totals,
    )
    updated = updated.model_copy(update={"user_remarks": text})
    services.state.pending_meals[telegram_id] = PendingMeal(
        identification=pending.identification,
        analysis=updated,
        open_food_facts_matches=pending.open_food_facts_matches,
        telegram_file_id=pending.telegram_file_id,
        image_bytes=pending.image_bytes,
        mime_type=pending.mime_type,
        edit_food_id=pending.edit_food_id,
    )
    logger.info(
        "Meal analysis revised | telegram_id=%s | calories=%s | source=%s | confidence=%.2f",
        telegram_id,
        updated.calories,
        updated.nutrition_source.value,
        updated.confidence,
    )
    await update.effective_message.reply_text(
        f"{format_food_analysis(updated)}\n\n{message('analysis_review')}",
        reply_markup=_make_meal_keyboard(),
    )


async def _handle_suggestion_freeform_feedback(
    update: Update,
    services: Services,
    telegram_id: int,
    text: str,
) -> None:
    suggestion = services.state.pending_suggestion_feedback.pop(telegram_id, None)
    if not suggestion:
        return
    logger.info(
        "Suggestion freeform feedback received | telegram_id=%s | suggestion_id=%s | length=%s",
        telegram_id,
        suggestion["id"],
        len(text),
    )
    services.repo.save_meal_suggestion_feedback(
        user_id=suggestion["user_id"],
        suggestion_id=suggestion["id"],
        feedback_text=text,
        selected_option_index=None,
    )
    logger.info("Suggestion feedback saved, regenerating | telegram_id=%s", telegram_id)
    await _generate_and_send_suggestions(update.effective_message, services, telegram_id)


async def _generate_and_send_suggestions(
    msg: Any,
    services: Services,
    telegram_id: int,
) -> None:
    loaded = _load_profile_and_plan(services, telegram_id)
    if not loaded:
        await msg.reply_text(_missing_profile_or_plan_message(services, telegram_id))
        return
    user_row, profile, plan = loaded
    tz = ZoneInfo(services.settings.app_timezone)
    now = datetime.now(tz)
    start = datetime.combine(now.date(), time.min, tzinfo=tz)
    end = start + timedelta(days=1)
    today_foods = services.repo.foods_between(user_row["id"], start.isoformat(), end.isoformat())
    feedback = services.repo.recent_suggestion_feedback(user_row["id"])
    recent_history = services.repo.recent_foods(user_row["id"], limit=20)
    logger.info(
        "Regenerating meal suggestions | telegram_id=%s | feedback_rows=%s",
        telegram_id,
        len(feedback),
    )
    response = await services.ai.suggest_meals(profile, plan, today_foods, feedback, now, recent_history)
    suggestion = services.repo.save_meal_suggestion(
        user_id=user_row["id"],
        options=[option.model_dump(mode="json") for option in response.options],
        context={"now": now.isoformat(), "today_food_count": len(today_foods), "regenerated": True},
    )
    services.state.pending_suggestion_feedback[telegram_id] = {
        "id": suggestion["id"],
        "user_id": user_row["id"],
        "options": response.options,
    }
    logger.info("Suggestions regenerated | telegram_id=%s | suggestion_id=%s", telegram_id, suggestion["id"])
    await msg.reply_text(
        f"{message('plan_food_intro')}\n\n{format_meal_suggestions(response)}",
        reply_markup=_make_suggestion_keyboard(),
    )


# ── Accept helpers (shared between callback and text paths) ──────────────────

async def _process_reset_plan(
    msg: Any,
    services: Services,
    telegram_id: int,
) -> None:
    loaded = _load_profile(services, telegram_id)
    if not loaded:
        await msg.reply_text(message("need_onboarding"))
        return
    user_row, profile = loaded
    await msg.reply_text(message("reset_plan_building"))
    try:
        plan = await services.ai.generate_plan(profile)
    except Exception as exc:
        if _is_openai_quota_error(exc):
            await msg.reply_text(AI_QUOTA_MESSAGE)
            return
        raise
    services.state.pending_plans[telegram_id] = plan
    logger.info(
        "Reset plan generated | telegram_id=%s | user_id=%s | calories=%s",
        telegram_id,
        user_row["id"],
        plan.daily_calories,
    )
    await msg.reply_text(
        f"{format_plan(plan)}\n\n{message('plan_review')}",
        reply_markup=_make_plan_keyboard(),
    )


async def _handle_text_meal(
    update: Update,
    services: Services,
    telegram_id: int,
    text: str,
) -> None:
    loaded = _load_profile_and_plan(services, telegram_id)
    if not loaded:
        await update.effective_message.reply_text(_missing_profile_or_plan_message(services, telegram_id))
        return
    user_row, profile, plan = loaded
    await _process_text_meal(update, services, telegram_id, user_row, profile, plan, text)


async def _process_text_meal(
    update: Update,
    services: Services,
    telegram_id: int,
    user_row: dict[str, Any],
    profile: Any,
    plan: Any,
    text: str,
    identification: MealIdentification | None = None,
) -> None:
    await update.effective_message.reply_text(message("log_processing"))
    tz = ZoneInfo(services.settings.app_timezone)
    now = datetime.now(tz)
    start_of_day = datetime(now.year, now.month, now.day, tzinfo=tz)
    end_of_day = start_of_day + timedelta(days=1)
    today_totals = services.repo.daily_macro_totals(
        user_row["id"],
        start_of_day.isoformat(),
        end_of_day.isoformat(),
    )
    recent_meals = services.repo.recent_foods(user_row["id"], limit=3)

    if identification is None:
        identification = await services.ai.identify_meal_from_text(text, profile, plan)
    logger.info(
        "Text meal identified | telegram_id=%s | items=%s | search_terms=%s",
        telegram_id,
        len(identification.visible_items),
        len(identification.search_terms),
    )
    matches = await _lookup_food_matches(services, identification.search_terms)
    analysis = await services.ai.analyze_meal(
        identification=identification,
        open_food_facts_matches=matches,
        profile=profile,
        plan=plan,
        now=now,
        today_totals=today_totals,
        recent_meals=recent_meals,
    )
    services.state.pending_meals[telegram_id] = PendingMeal(
        identification=identification,
        analysis=analysis,
        open_food_facts_matches=matches,
        telegram_file_id="",
        image_bytes=b"",
        mime_type="",
    )
    logger.info(
        "Text meal analysis ready | telegram_id=%s | calories=%s | confidence=%.2f",
        telegram_id,
        analysis.calories,
        analysis.confidence,
    )
    await update.effective_message.reply_text(
        f"{format_food_analysis(analysis)}\n\n{message('analysis_review')}",
        reply_markup=_make_meal_keyboard(),
    )


async def _handle_photo_multi_add(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    services: Services,
    telegram_id: int,
) -> None:
    loaded = _load_profile_and_plan(services, telegram_id)
    if not loaded:
        services.state.pending_photo_groups.pop(telegram_id, None)
        await update.effective_message.reply_text(_missing_profile_or_plan_message(services, telegram_id))
        return
    user_row, profile, plan = loaded

    file_id = _photo_file_id(update)
    logger.info("Multi-photo: downloading additional image | telegram_id=%s | file_id=%s", telegram_id, _short_id(file_id))
    telegram_file = await context.bot.get_file(file_id)
    image_bytes = bytes(await telegram_file.download_as_bytearray())
    mime_type = "image/jpeg"

    services.state.pending_photo_groups[telegram_id].append((image_bytes, mime_type, file_id))
    accumulated = services.state.pending_photo_groups[telegram_id]
    count = len(accumulated)
    logger.info("Multi-photo group size | telegram_id=%s | count=%s", telegram_id, count)

    await update.effective_message.reply_text(message("photo_analyzing_multi").format(count=count))

    tz = ZoneInfo(services.settings.app_timezone)
    now = datetime.now(tz)
    start_of_day = datetime(now.year, now.month, now.day, tzinfo=tz)
    end_of_day = start_of_day + timedelta(days=1)
    today_totals = services.repo.daily_macro_totals(
        user_row["id"],
        start_of_day.isoformat(),
        end_of_day.isoformat(),
    )
    recent_meals = services.repo.recent_foods(user_row["id"], limit=3)

    images = [(img_bytes, mime) for img_bytes, mime, _ in accumulated]
    identification = await services.ai.identify_meal_multi(images, profile, plan)
    logger.info(
        "Multi-photo meal identified | telegram_id=%s | images=%s | items=%s",
        telegram_id,
        count,
        len(identification.visible_items),
    )
    matches = await _lookup_food_matches(services, identification.search_terms)
    analysis = await services.ai.analyze_meal(
        identification=identification,
        open_food_facts_matches=matches,
        profile=profile,
        plan=plan,
        now=now,
        today_totals=today_totals,
        recent_meals=recent_meals,
    )

    last_file_id = accumulated[-1][2]
    last_image_bytes = accumulated[-1][0]
    last_mime = accumulated[-1][1]
    services.state.pending_photo_groups.pop(telegram_id, None)
    services.state.pending_meals[telegram_id] = PendingMeal(
        identification=identification,
        analysis=analysis,
        open_food_facts_matches=matches,
        telegram_file_id=last_file_id,
        image_bytes=last_image_bytes,
        mime_type=last_mime,
    )
    logger.info(
        "Multi-photo meal analysis ready | telegram_id=%s | calories=%s | confidence=%.2f",
        telegram_id,
        analysis.calories,
        analysis.confidence,
    )
    await update.effective_message.reply_text(
        f"{format_food_analysis(analysis)}\n\n{message('analysis_review')}",
        reply_markup=_make_meal_keyboard(),
    )


async def _process_plan_accept(
    msg: Any,
    services: Services,
    telegram_id: int,
) -> None:
    loaded = _load_profile(services, telegram_id)
    if not loaded or telegram_id not in services.state.pending_plans:
        await msg.reply_text(message("need_onboarding"))
        return
    user_row, profile = loaded
    current_plan = services.state.pending_plans[telegram_id]

    logger.info("Plan accepted | telegram_id=%s | user_id=%s", telegram_id, user_row["id"])
    services.repo.insert_plan(user_row["id"], current_plan)
    _persist_default_reminders(services, user_row["id"], profile.abs_reminder_enabled)
    services.state.pending_plans.pop(telegram_id, None)
    services.reminders.schedule_for_user(
        telegram_id,
        profile.abs_reminder_enabled,
    )
    logger.info("Plan saved and reminders scheduled | telegram_id=%s | user_id=%s", telegram_id, user_row["id"])
    await msg.reply_text(message("plan_saved"))


async def _process_meal_accept(
    msg: Any,
    services: Services,
    telegram_id: int,
) -> None:
    loaded = _load_profile_and_plan(services, telegram_id)
    if not loaded or telegram_id not in services.state.pending_meals:
        await msg.reply_text(_missing_profile_or_plan_message(services, telegram_id))
        return
    user_row, profile, plan = loaded
    pending = services.state.pending_meals[telegram_id]
    override_date = services.state.pending_meal_dates.pop(telegram_id, None)
    analysis = pending.analysis.model_copy(update={
        "user_remarks": pending.analysis.user_remarks,
        **({"consumed_at": override_date} if override_date else {}),
    })

    logger.info("Meal accepted | telegram_id=%s | user_id=%s | calories=%s | date=%s", telegram_id, user_row["id"], analysis.calories, analysis.consumed_at)
    if pending.edit_food_id:
        services.repo.update_food(pending.edit_food_id, analysis)
        services.state.pending_meals.pop(telegram_id, None)
        services.state.last_meal_date[telegram_id] = date.today()
        logger.info("Meal updated | telegram_id=%s | food_id=%s", telegram_id, pending.edit_food_id)
        await msg.reply_text(message("meal_updated"))
    else:
        services.repo.insert_food_analysis(user_row["id"], analysis, pending.telegram_file_id)
        services.state.pending_meals.pop(telegram_id, None)
        services.state.last_meal_date[telegram_id] = date.today()
        logger.info("Meal saved | telegram_id=%s | user_id=%s", telegram_id, user_row["id"])
        await msg.reply_text(message("meal_saved"))


async def _do_edit_meal(
    msg: Any,
    services: Services,
    telegram_id: int,
    food: dict[str, Any],
) -> None:
    analysis = _food_analysis_from_row(food)
    identification = MealIdentification(
        visible_items=[FoodItemEstimate(name=food.get("name", "ארוחה"), confidence=float(food.get("confidence") or 0.5))],
        search_terms=[food.get("name", "")],
        notes="",
    )
    services.state.pending_meals[telegram_id] = PendingMeal(
        identification=identification,
        analysis=analysis,
        open_food_facts_matches=[],
        telegram_file_id=food.get("telegram_file_id") or "",
        image_bytes=b"",
        mime_type="",
        edit_food_id=food["id"],
    )
    logger.info("Edit meal loaded | telegram_id=%s | food_id=%s", telegram_id, food["id"])
    await msg.reply_text(
        message("edit_meal_loaded").format(summary=format_food_analysis(analysis)),
        reply_markup=_make_meal_keyboard(),
    )


async def _do_delete_confirm(
    msg: Any,
    services: Services,
    telegram_id: int,
    food: dict[str, Any],
) -> None:
    fv = (food.get("food_values") or [{}])[0]
    calories = float(fv.get("calories") or 0)
    services.state.pending_delete[telegram_id] = food["id"]
    logger.info("Delete pending | telegram_id=%s | food_id=%s", telegram_id, food["id"])
    await msg.reply_text(
        message("delete_confirm_prompt").format(name=food.get("name", "ארוחה"), calories=calories),
        reply_markup=_make_delete_keyboard(),
    )


async def _save_weight(
    update: Update,
    services: Services,
    user_row: dict[str, Any],
    weight_kg: float,
) -> None:
    if not 25 <= weight_kg <= 400:
        await update.effective_message.reply_text(message("weight_entry_prompt"))
        return

    services.repo.log_weight(user_row["id"], weight_kg)
    recent = services.repo.recent_weights(user_row["id"], limit=30)
    reply = format_weight_logged(weight_kg, recent)
    await update.effective_message.reply_text(reply)

    profile = services.repo.user_profile_from_row(user_row)
    divergence = check_weight_divergence(
        recent,
        profile.goal_type.value,
        profile.goal_rate_kg_per_week,
    )
    if divergence:
        logger.info("Weight divergence detected | telegram_id=%s | msg_len=%s", user_row["telegram_id"], len(divergence))
        await update.effective_message.reply_text(divergence)


# ── Keyboard builders ─────────────────────────────────────────────────────────

def _make_plan_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ אישור", callback_data="plan_accept"),
            InlineKeyboardButton("✏️ שינויים", callback_data="plan_change"),
        ]
    ])


def _make_meal_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ שמור ארוחה", callback_data="meal_accept"),
            InlineKeyboardButton("✏️ תיקון", callback_data="meal_correct"),
        ],
        [
            InlineKeyboardButton("📅 תאריך אחר", callback_data="meal_date_picker"),
            InlineKeyboardButton("📸 הוסף תמונה", callback_data="photo_add_more"),
        ],
        [
            InlineKeyboardButton("🗑️ ביטול", callback_data="meal_cancel"),
        ],
    ])


def _make_date_picker_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("אתמול", callback_data="meal_date_1"),
            InlineKeyboardButton("לפני יומיים", callback_data="meal_date_2"),
            InlineKeyboardButton("לפני 3 ימים", callback_data="meal_date_3"),
        ],
        [
            InlineKeyboardButton("❌ ביטול", callback_data="meal_date_cancel"),
        ],
    ])


def _make_delete_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🗑️ מחק", callback_data="meal_delete_confirm"),
            InlineKeyboardButton("❌ ביטול", callback_data="meal_delete_cancel"),
        ]
    ])


def _make_suggestion_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("1️⃣ אפשרות 1", callback_data="suggestion_pick_0"),
            InlineKeyboardButton("2️⃣ אפשרות 2", callback_data="suggestion_pick_1"),
            InlineKeyboardButton("3️⃣ אפשרות 3", callback_data="suggestion_pick_2"),
        ],
        [
            InlineKeyboardButton("✍️ משוב חופשי", callback_data="suggestion_feedback"),
            InlineKeyboardButton("🔄 הצע שוב", callback_data="suggestion_regenerate"),
            InlineKeyboardButton("✖️ סגור", callback_data="suggestion_dismiss"),
        ],
    ])


_MEAL_ICONS = {"breakfast": "🌅", "lunch": "🍽️", "dinner": "🌙", "snack": "🍎"}


def _make_meal_selection_keyboard(meals: list[dict], action_prefix: str) -> InlineKeyboardMarkup:
    rows = []
    for i, meal in enumerate(meals):
        name = meal.get("name") or "ארוחה"
        if len(name) > 20:
            name = name[:18] + "…"
        fv = (meal.get("food_values") or [{}])[0]
        calories = int(float(fv.get("calories") or 0))
        icon = _MEAL_ICONS.get(meal.get("meal_type") or "", "🍴")
        label = f"{icon} {name} — {calories} קק״ל"
        rows.append([InlineKeyboardButton(label, callback_data=f"{action_prefix}_{i}")])
    return InlineKeyboardMarkup(rows)


def _make_admin_keyboard(users: list[dict[str, Any]]) -> InlineKeyboardMarkup:
    rows = []
    for user in users:
        name = user.get("name") or "משתמש"
        if len(name) > 24:
            name = name[:22] + "…"
        tg_id = user.get("telegram_id")
        rows.append([InlineKeyboardButton(f"👤 {name} ({tg_id})", callback_data=f"admin_pick_{tg_id}")])
    rows.append([InlineKeyboardButton("↩️ צא ממצב צפייה", callback_data="admin_exit")])
    return InlineKeyboardMarkup(rows)


def _make_reset_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ אפס תוכנית", callback_data="reset_plan_confirm"),
            InlineKeyboardButton("❌ ביטול", callback_data="reset_plan_cancel"),
        ]
    ])


# ── Internal helpers ──────────────────────────────────────────────────────────

async def _dismiss_keyboard(query: Any) -> None:
    try:
        await query.edit_message_reply_markup(reply_markup=None)
    except BadRequest:
        pass


def _is_openai_quota_error(error: BaseException | None) -> bool:
    if error is None:
        return False
    code = getattr(error, "code", None)
    if code == "insufficient_quota":
        return True
    body = getattr(error, "body", None)
    if isinstance(body, dict) and body.get("code") == "insufficient_quota":
        return True
    text = str(error).lower()
    return "insufficient_quota" in text or "exceeded your current quota" in text


async def _lookup_food_matches(services: Services, search_terms: list[str]) -> list[Any]:
    unique_terms = list(dict.fromkeys(term for term in search_terms if term.strip()))[:5]
    logger.info("Looking up Open Food Facts matches | terms=%s", len(unique_terms))
    results = await asyncio.gather(
        *[services.food_data.search_best_match(term) for term in unique_terms],
        return_exceptions=True,
    )
    matches = []
    seen_codes: set[str] = set()
    for result in results:
        if isinstance(result, Exception) or result is None:
            if isinstance(result, Exception):
                logger.warning("Open Food Facts lookup failed for one term | error=%s", result)
            continue
        key = result.code or result.product_name
        if key in seen_codes:
            continue
        seen_codes.add(key)
        matches.append(result)
    logger.info("Open Food Facts lookup complete | terms=%s | matches=%s", len(unique_terms), len(matches))
    return matches


def _persist_default_reminders(services: Services, user_id: str, abs_enabled: bool) -> None:
    rows = reminder_rows(abs_enabled)
    logger.info("Persisting default reminders | user_id=%s | count=%s | abs_enabled=%s", user_id, len(rows), abs_enabled)
    for row in rows:
        services.repo.upsert_reminder(
            user_id=user_id,
            reminder_type=str(row["reminder_type"]),
            schedule=str(row["schedule"]),
            enabled=True,
            metadata={"ai_based": row["ai_based"], "text": row["text"]},
        )


def _state_name(services: Services, telegram_id: int) -> str:
    if telegram_id in services.state.pending_weight_entry:
        return "pending_weight"
    if telegram_id in services.state.onboarding_steps:
        return f"onboarding:{services.state.onboarding_steps[telegram_id].value}"
    if telegram_id in services.state.pending_plans:
        return "pending_plan"
    if telegram_id in services.state.pending_meals:
        return "pending_meal"
    if telegram_id in services.state.pending_suggestion_feedback:
        return "pending_suggestion_feedback"
    if telegram_id in services.state.pending_text_meal:
        return "pending_text_meal"
    if telegram_id in services.state.pending_photo_groups:
        return "pending_photo_group"
    return "idle"


def _food_analysis_from_row(food: dict[str, Any]) -> FoodAnalysis:
    fv = (food.get("food_values") or [{}])[0]
    return FoodAnalysis(
        name=food.get("name") or "ארוחה",
        meal_type=food.get("meal_type") or "unknown",
        kosher_type=food.get("food_type") or "unknown",
        consumed_at=datetime.fromisoformat(food["date"]) if food.get("date") else None,
        calories=float(fv.get("calories") or 0),
        protein_g=float(fv.get("protein_g") or 0),
        carbs_g=float(fv.get("carbs_g") or 0),
        fat_g=float(fv.get("fat_g") or 0),
        sugar_g=float(fv.get("sugar_g") or 0),
        fiber_g=float(fv.get("fiber_g") or 0),
        sodium_mg=float(fv.get("sodium_mg") or 0),
        confidence=float(food.get("confidence") or 0.5),
        nutrition_source=food.get("nutrition_source") or "ai_estimate",
        serving_description=food.get("serving_description") or "",
        serving_size_g=food.get("serving_size_g"),
        ai_notes=food.get("ai_notes") or "",
        user_remarks=food.get("user_remarks") or "",
    )


def _short_day_label(date_str: str) -> str:
    _WD = ["ב׳", "ג׳", "ד׳", "ה׳", "ו׳", "ש׳", "א׳"]
    try:
        d = date.fromisoformat(date_str)
        return f"{_WD[d.weekday()]} {d.day:02d}/{d.month:02d}"
    except (ValueError, AttributeError):
        return date_str[:10]


def _short_id(value: str | None) -> str:
    if not value:
        return "none"
    if len(value) <= 10:
        return value
    return f"{value[:6]}...{value[-4:]}"


def _load_profile(services: Services, telegram_id: int) -> tuple[dict[str, Any], UserProfile] | None:
    row = services.repo.get_user_by_telegram_id(telegram_id)
    if not row:
        return None
    return row, services.repo.user_profile_from_row(row)


def _load_profile_and_plan(
    services: Services,
    telegram_id: int,
) -> tuple[dict[str, Any], UserProfile, DietPlan] | None:
    loaded = _load_profile(services, telegram_id)
    if not loaded:
        return None
    user_row, profile = loaded
    plan_row = services.repo.get_active_plan(user_row["id"])
    if not plan_row:
        return None
    return user_row, profile, services.repo.plan_from_row(plan_row)


def _missing_profile_or_plan_message(services: Services, telegram_id: int) -> str:
    row = services.repo.get_user_by_telegram_id(telegram_id)
    if not row:
        return message("need_onboarding")
    return message("need_plan")


def _photo_file_id(update: Update) -> str:
    message_obj = update.effective_message
    if message_obj.photo:
        return message_obj.photo[-1].file_id
    if message_obj.document:
        return message_obj.document.file_id
    raise ValueError("No image file found.")


def _is_accept(text: str) -> bool:
    return text.strip().lower() in {"accept", "approve", "yes", "ok", "save", "אישור", "כן", "שמור"}


def _resolve_target_id(services: Services, telegram_id: int) -> int:
    """Return impersonated target id if admin is viewing another user, else self."""
    return services.state.admin_view_target.get(telegram_id, telegram_id)


def _view_banner(services: Services, telegram_id: int, target_id: int, user_row: dict[str, Any]) -> str:
    if target_id == telegram_id:
        return ""
    return message("admin_viewing_banner").format(name=user_row.get("name") or str(target_id))


def _is_admin(services: Services, telegram_id: int) -> bool:
    row = services.repo.get_user_by_telegram_id(telegram_id)
    return bool(row and row.get("is_admin"))


def _telegram_id(update: Update) -> int:
    if not update.effective_user:
        raise RuntimeError("Update has no effective user.")
    return int(update.effective_user.id)


def _services(context: ContextTypes.DEFAULT_TYPE) -> Services:
    return context.application.bot_data["services"]


def _services_from_application(application: Application) -> Services:
    return application.bot_data["services"]


