"""Shared service container and small helpers used by every handler module."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from telegram import Update
from telegram.ext import Application, ContextTypes

from .config import Settings
from .domain import DietPlan, UserProfile
from .localization import message

AI_QUOTA_MESSAGE = (
    "שירות ה-AI אינו זמין כרגע (חריגה ממכסה). "
    "בדוק את חיוב OpenAI ונסה שוב."
)
DB_DOWN_MESSAGE = "⚠️ מסד הנתונים לא זמין כרגע. נסה שוב בעוד כמה דקות."


@dataclass
class Services:
    settings: Settings
    repo: Any  # repository.AsyncRepository
    ai: Any  # openai_service.OpenAIService
    food_data: Any  # open_food_facts.OpenFoodFactsClient
    reminders: Any  # reminders.ReminderService
    state: Any  # runtime_state.RuntimeState
    store: Any = None  # state_store.StateStore
    resolver: Any = None  # meal_pipeline.NutritionResolver
    health: Any = None  # health.HealthMonitor
    usda: Any = None  # usda.UsdaClient
    # Admins from the DB (users.is_admin), cached at startup so alerts work while Supabase is down.
    bot_admin_ids: list[int] = field(default_factory=list)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.settings.app_timezone)

    def now(self) -> datetime:
        return datetime.now(self.tz)

    def day_window(self, now: datetime | None = None) -> tuple[str, str]:
        now = now or self.now()
        start = datetime(now.year, now.month, now.day, tzinfo=self.tz)
        return start.isoformat(), (start + timedelta(days=1)).isoformat()


def get_services(context: ContextTypes.DEFAULT_TYPE) -> Services:
    return context.application.bot_data["services"]


def services_from_application(application: Application) -> Services:
    return application.bot_data["services"]


def telegram_id_of(update: Update) -> int:
    if not update.effective_user:
        raise RuntimeError("Update has no effective user.")
    return int(update.effective_user.id)


async def load_profile(services: Services, telegram_id: int) -> tuple[dict[str, Any], UserProfile] | None:
    row = await services.repo.get_user_by_telegram_id(telegram_id)
    if not row:
        return None
    return row, services.repo.user_profile_from_row(row)


async def load_profile_and_plan(
    services: Services,
    telegram_id: int,
) -> tuple[dict[str, Any], UserProfile, DietPlan] | None:
    loaded = await load_profile(services, telegram_id)
    if not loaded:
        return None
    user_row, profile = loaded
    plan_row = await services.repo.get_active_plan(user_row["id"])
    if not plan_row:
        return None
    return user_row, profile, services.repo.plan_from_row(plan_row)


async def missing_profile_or_plan_message(services: Services, telegram_id: int) -> str:
    row = await services.repo.get_user_by_telegram_id(telegram_id)
    return message("need_onboarding") if not row else message("need_plan")


async def is_admin(services: Services, telegram_id: int) -> bool:
    if telegram_id in services.settings.admin_telegram_ids:
        return True
    row = await services.repo.get_user_by_telegram_id(telegram_id)
    return bool(row and row.get("is_admin"))


def resolve_target_id(services: Services, telegram_id: int) -> int:
    """Return impersonated target id if admin is viewing another user, else self."""
    return services.state.admin_view_target.get(telegram_id, telegram_id)


def view_banner(telegram_id: int, target_id: int, user_row: dict[str, Any]) -> str:
    if target_id == telegram_id:
        return ""
    return message("admin_viewing_banner").format(name=user_row.get("name") or str(target_id))


def is_openai_quota_error(error: BaseException | None) -> bool:
    if error is None:
        return False
    if getattr(error, "code", None) == "insufficient_quota":
        return True
    body = getattr(error, "body", None)
    if isinstance(body, dict) and body.get("code") == "insufficient_quota":
        return True
    text = str(error).lower()
    return "insufficient_quota" in text or "exceeded your current quota" in text


def is_accept(text: str) -> bool:
    return text.strip().lower() in {"accept", "approve", "yes", "ok", "save", "אישור", "כן", "שמור"}


def short_id(value: str | None) -> str:
    if not value:
        return "none"
    if len(value) <= 10:
        return value
    return f"{value[:6]}...{value[-4:]}"
