from __future__ import annotations

import os
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    telegram_bot_token: str
    openai_api_key: str
    openai_model: str
    openai_high_accuracy_model: str
    supabase_url: str
    supabase_service_role_key: str
    app_timezone: str
    open_food_facts_user_agent: str
    log_level: str
    open_food_facts_base_url: str = "https://world.openfoodfacts.org"

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        return cls(
            telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
            openai_api_key=os.getenv("OPENAI_API_KEY", ""),
            openai_model=os.getenv("OPENAI_MODEL", "gpt-5.4-mini"),
            openai_high_accuracy_model=os.getenv("OPENAI_HIGH_ACCURACY_MODEL", "gpt-5.5"),
            supabase_url=os.getenv("SUPABASE_URL", ""),
            supabase_service_role_key=os.getenv("SUPABASE_SERVICE_ROLE_KEY", ""),
            app_timezone=os.getenv("APP_TIMEZONE", "Asia/Jerusalem"),
            open_food_facts_user_agent=os.getenv(
                "OPEN_FOOD_FACTS_USER_AGENT",
                "CalorieTrackerBot/0.1 local-dev contact:you@example.com",
            ),
            log_level=os.getenv("LOG_LEVEL", "INFO"),
            open_food_facts_base_url=os.getenv(
                "OPEN_FOOD_FACTS_BASE_URL", "https://world.openfoodfacts.org"
            ),
        )

    def validate_runtime(self) -> None:
        missing = [
            name
            for name, value in [
                ("TELEGRAM_BOT_TOKEN", self.telegram_bot_token),
                ("OPENAI_API_KEY", self.openai_api_key),
                ("SUPABASE_URL", self.supabase_url),
                ("SUPABASE_SERVICE_ROLE_KEY", self.supabase_service_role_key),
                ("OPEN_FOOD_FACTS_USER_AGENT", self.open_food_facts_user_agent),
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
