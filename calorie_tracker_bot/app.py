"""Entry point: builds services, registers handlers, runs startup in the background."""
from __future__ import annotations

import asyncio
import logging

from telegram import Update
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
from .handlers.admin import admin_command, exit_view_command, health_command, questions_command, test_reminders_command
from .handlers.callbacks import handle_callback
from .handlers.commands import (
    delete_command,
    edit_command,
    halavi,
    help_command,
    log_command,
    plan_food,
    stats_command,
    today_command,
    week_command,
    weight_command,
)
from .handlers.meals import handle_photo
from .handlers.onboarding_flow import reset_plan_command, start
from .handlers.reminder_settings import reminders_command
from .handlers.text import handle_text
from .health import HealthMonitor, admin_ids, retry_with_backoff
from .logging_config import configure_logging
from .meal_pipeline import NutritionResolver
from .open_food_facts import OpenFoodFactsClient
from .openai_service import OpenAIService
from .reminders import ReminderService, restore_user_reminders
from .repository import AsyncRepository, SupabaseRepository
from .runtime_state import RuntimeState
from .services import (
    AI_QUOTA_MESSAGE,
    DB_DOWN_MESSAGE,
    Services,
    is_openai_quota_error,
    services_from_application,
)
from .state_store import StateStore
from .update_processor import PerUserUpdateProcessor

logger = logging.getLogger(__name__)

HEALTH_CHECK_MINUTES = 10
KEEPALIVE_HOUR, KEEPALIVE_MINUTE = 4, 17


def build_services(settings: Settings) -> Services:
    health = HealthMonitor()
    repo = AsyncRepository(SupabaseRepository(settings.supabase_url, settings.supabase_service_role_key), health)
    state = RuntimeState()
    food_data = OpenFoodFactsClient(
        user_agent=settings.open_food_facts_user_agent,
        base_url=settings.open_food_facts_base_url,
    )
    from .usda import UsdaClient

    usda = UsdaClient(api_key=settings.usda_api_key)
    reminders = ReminderService(
        repo,
        state,
        settings.app_timezone,
        special_abs_ids=settings.special_abs_telegram_ids,
    )
    return Services(
        settings=settings,
        repo=repo,
        ai=OpenAIService(
            api_key=settings.openai_api_key,
            vision_model=settings.openai_vision_model,
            chat_model=settings.openai_chat_model,
            plan_model=settings.openai_plan_model,
            health=health,
        ),
        food_data=food_data,
        reminders=reminders,
        state=state,
        store=StateStore(repo, state, today_fn=reminders.today),
        resolver=NutritionResolver(usda=usda, off=food_data),
        health=health,
        usda=usda,
    )


def main() -> None:
    settings = Settings.from_env()
    configure_logging(settings.log_level)
    logger.info(
        "Starting calorie tracker bot | timezone=%s | vision_model=%s | chat_model=%s | plan_model=%s",
        settings.app_timezone,
        settings.openai_vision_model,
        settings.openai_chat_model,
        settings.openai_plan_model,
    )
    settings.validate_runtime()
    if not settings.bot_password:
        logger.warning("BOT_PASSWORD is not set — new users cannot register (existing users unaffected)")
    services = build_services(settings)

    application = (
        Application.builder()
        .token(settings.telegram_bot_token)
        .request(HTTPXRequest(connect_timeout=30, read_timeout=60, write_timeout=60, pool_timeout=30, media_write_timeout=120))
        .get_updates_request(HTTPXRequest(connect_timeout=30, read_timeout=90, write_timeout=60, pool_timeout=30))
        # Handle different users' messages concurrently (one slow photo no longer blocks everyone).
        .concurrent_updates(PerUserUpdateProcessor(8))
        .post_init(_post_init)
        .post_shutdown(_post_shutdown)
        .build()
    )
    application.bot_data["services"] = services
    register_handlers(application)
    # bootstrap_retries=-1: keep retrying Telegram at startup instead of crashing.
    application.run_polling(allowed_updates=Update.ALL_TYPES, bootstrap_retries=-1)


def register_handlers(application: Application) -> None:
    commands = {
        "start": start,
        "help": help_command,
        ("plan_food", "planfood"): plan_food,
        "halavi": halavi,
        "today": today_command,
        "week": week_command,
        "stats": stats_command,
        "weight": weight_command,
        "log": log_command,
        "edit": edit_command,
        "delete": delete_command,
        ("reset", "reset_plan"): reset_plan_command,
        "reminders": reminders_command,
        "admin": admin_command,
        "questions": questions_command,
        "exit_view": exit_view_command,
        "test_reminders": test_reminders_command,
        "health": health_command,
    }
    for names, handler in commands.items():
        application.add_handler(CommandHandler(list(names) if isinstance(names, tuple) else names, handler))
    application.add_handler(CallbackQueryHandler(handle_callback))
    application.add_handler(MessageHandler(filters.PHOTO | filters.Document.IMAGE, handle_photo))
    application.add_handler(MessageHandler(filters.TEXT, handle_text))
    application.add_error_handler(error_handler)


# ── Startup / background jobs ────────────────────────────────────────────────

async def _post_init(application: Application) -> None:
    services = services_from_application(application)
    services.health.set_notifier(lambda text: _alert_admins(application, text))
    services.reminders.set_send_message(application.bot.send_message)
    services.reminders.start()
    services.reminders.add_interval_job(lambda: _health_check(services), "system:health", HEALTH_CHECK_MINUTES)
    services.reminders.add_daily_job(lambda: _keepalive(services), "system:keepalive", KEEPALIVE_HOUR, KEEPALIVE_MINUTE)
    # Don't block (or crash) startup on Supabase: restore in the background, retrying with backoff.
    task = asyncio.get_running_loop().create_task(_restore_with_retry(services))
    application.bot_data["boot_task"] = task
    logger.info("Bot started; state/reminder restore running in background")


async def _restore_with_retry(services: Services) -> None:
    async def restore() -> None:
        services.bot_admin_ids = await services.repo.list_admin_telegram_ids()
        try:
            await services.store.load()
        except Exception as exc:
            # Missing bot_state table shouldn't stop reminders from being restored.
            logger.warning("Conversation state not restored (run the migration?) | error=%s", exc)
        users = await services.repo.get_users_for_reminder_restore()
        for user in users:
            await restore_user_reminders(services.repo, services.reminders, user)
        logger.info("Boot restore complete | users=%s", len(users))

    await retry_with_backoff(restore, what="Startup restore from Supabase")


async def _health_check(services: Services) -> None:
    try:
        await asyncio.wait_for(asyncio.to_thread(services.repo.sync.ping), timeout=30)
        services.health.record_success("supabase")
    except Exception as exc:
        services.health.record_failure("supabase", exc)
    try:
        await asyncio.wait_for(services.ai.ping(), timeout=30)
        services.health.record_success("openai")
    except Exception as exc:
        services.health.record_failure("openai", exc)


async def _keepalive(services: Services) -> None:
    async def touch() -> None:
        await asyncio.to_thread(services.repo.sync.keepalive)

    try:
        await retry_with_backoff(touch, what="Supabase keep-alive", max_attempts=5, initial_delay=30)
        logger.info("Supabase keep-alive done")
    except Exception as exc:
        services.health.record_failure("supabase", exc)


async def _alert_admins(application: Application, text: str) -> None:
    services = services_from_application(application)
    recipients = admin_ids(services.settings.admin_telegram_ids, services.bot_admin_ids)
    if not recipients:
        logger.warning("No admin to alert (set ADMIN_TELEGRAM_IDS) | text=%s", text)
        return
    for chat_id in recipients:
        try:
            await application.bot.send_message(chat_id=chat_id, text=text)
        except Exception as exc:
            logger.warning("Admin alert failed | chat_id=%s | error=%s", chat_id, type(exc).__name__)


async def _post_shutdown(application: Application) -> None:
    services = services_from_application(application)
    services.reminders.shutdown()
    task = application.bot_data.get("boot_task")
    if task and not task.done():
        task.cancel()
    for client in (services.usda, services.food_data):
        try:
            await client.aclose()
        except Exception:
            pass


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    error = context.error
    logger.error(
        "Unhandled bot error | error_type=%s | error=%s",
        type(error).__name__ if error else None,
        error,
        exc_info=(type(error), error, error.__traceback__) if error else None,
    )
    if not isinstance(update, Update) or not update.effective_message:
        return
    services = context.application.bot_data.get("services")
    if is_openai_quota_error(error):
        text = AI_QUOTA_MESSAGE
    elif services is not None and services.health.is_down("supabase"):
        text = DB_DOWN_MESSAGE
    else:
        text = "משהו השתבש. נסה שוב בעוד רגע."
    try:
        await update.effective_message.reply_text(text)
    except Exception:
        pass
