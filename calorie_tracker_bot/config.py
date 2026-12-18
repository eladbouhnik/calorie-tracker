from __future__ import annotations

import os
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from dotenv import load_dotenv


def _int_list(raw: str) -> tuple[int, ...]:
    values: list[int] = []
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            values.append(int(part))
    return tuple(values)


@dataclass(frozen=True)
class Settings:
    telegram_bot_token: str
    openai_api_key: str
    # One vision call per photo (identification + grams only).
    openai_vision_model: str
    # Cheap model for chat, classification, text-meal parsing and corrections.
    openai_chat_model: str
    # Plan writing / meal suggestions (low volume, a bit more care).
    openai_plan_model: str
    supabase_url: str
    supabase_service_role_key: str
    app_timezone: str
    open_food_facts_user_agent: str
    log_level: str
    open_food_facts_base_url: str = "https://world.openfoodfacts.org"
    usda_api_key: str = "DEMO_KEY"
    # Secrets / personal data that must never live in the public repo.
    bot_password: str = ""
    admin_telegram_ids: tuple[int, ...] = field(default_factory=tuple)
    special_abs_telegram_ids: tuple[int, ...] = field(default_factory=tuple)

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        # The old OPENAI_MODEL / OPENAI_HIGH_ACCURACY_MODEL variables are no longer read.
        return cls(
            telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
            openai_api_key=os.getenv("OPENAI_API_KEY", ""),
            # Prices (OpenAI pricing page, per 1M tokens in/out): gpt-6.1-terra $1/$5, gpt-6-luna $0.10/$0.50.
            openai_vision_model=os.getenv("OPENAI_VISION_MODEL") or "gpt-6.1-terra",
            openai_chat_model=os.getenv("OPENAI_CHAT_MODEL") or "gpt-6-luna",
            openai_plan_model=os.getenv("OPENAI_PLAN_MODEL") or "gpt-6.1-terra",
            supabase_url=os.getenv("SUPABASE_URL", ""),
            supabase_service_role_key=os.getenv("SUPABASE_SERVICE_ROLE_KEY", ""),
            app_timezone=os.getenv("APP_TIMEZONE", "Asia/Jerusalem"),
            open_food_facts_user_agent=os.getenv(
                "OPEN_FOOD_FACTS_USER_AGENT",
                "CalorieTrackerBot/0.3",
            ),
            log_level=os.getenv("LOG_LEVEL", "INFO"),
            open_food_facts_base_url=os.getenv(
                "OPEN_FOOD_FACTS_BASE_URL", "https://world.openfoodfacts.org"
            ),
            usda_api_key=os.getenv("USDA_API_KEY") or "DEMO_KEY",
            bot_password=os.getenv("BOT_PASSWORD", "").strip(),
            admin_telegram_ids=_int_list(os.getenv("ADMIN_TELEGRAM_IDS", "")),
            special_abs_telegram_ids=_int_list(os.getenv("SPECIAL_ABS_TELEGRAM_IDS", "")),
        )

    def validate_runtime(self) -> None:
        missing = [
            name
            for name, value in [
                ("TELEGRAM_BOT_TOKEN", self.telegram_bot_token),
                ("OPENAI_API_KEY", self.openai_api_key),
                ("SUPABASE_URL", self.supabase_url),
                ("SUPABASE_SERVICE_ROLE_KEY", self.supabase_service_role_key),
            ]
            if not value
        ]
        if missing:
            joined = ", ".join(missing)
            raise RuntimeError(f"Missing required environment variables: {joined}")

        try:
            ZoneInfo(self.app_timezone)
        except Exception as exc:
            raise RuntimeError(f"Invalid APP_TIMEZONE: {self.app_timezone}") from exc
