"""Pre-deploy checks, run on the server: python -m calorie_tracker_bot.preflight

Exits non-zero if something would break the bot. Prints no secret values.
"""
from __future__ import annotations

import asyncio
import sys

from .config import Settings


async def _check(settings: Settings) -> list[str]:
    problems: list[str] = []

    def ok(text: str) -> None:
        print(f"  OK   {text}")

    def bad(text: str) -> None:
        print(f"  FAIL {text}")
        problems.append(text)

    def warn(text: str) -> None:
        print(f"  WARN {text}")

    print("Environment")
    try:
        settings.validate_runtime()
        ok("required variables present")
    except RuntimeError as exc:
        bad(str(exc))
        return problems
    ok("BOT_PASSWORD set") if settings.bot_password else warn("BOT_PASSWORD not set — new users can't register")
    ok("ADMIN_TELEGRAM_IDS set") if settings.admin_telegram_ids else warn(
        "ADMIN_TELEGRAM_IDS not set — outage alerts go only to users.is_admin"
    )
    if settings.usda_api_key == "DEMO_KEY":
        warn("USDA_API_KEY not set — using DEMO_KEY (low rate limit). Free key: https://api.data.gov/signup")

    print("Supabase")
    from .repository import SupabaseRepository

    repo = SupabaseRepository(settings.supabase_url, settings.supabase_service_role_key)
    try:
        await asyncio.to_thread(repo.ping)
        ok("reachable")
    except Exception as exc:
        bad(f"not reachable: {type(exc).__name__}")
        return problems
    try:
        await asyncio.to_thread(repo.load_all_state)
        ok("bot_state table exists")
    except Exception:
        bad("bot_state table missing — run supabase/migrations/2026_12_bot_state_and_usda.sql in the SQL editor")

    print("OpenAI")
    from openai import AsyncOpenAI

    client = AsyncOpenAI(api_key=settings.openai_api_key)
    for role, model in (
        ("vision", settings.openai_vision_model),
        ("chat", settings.openai_chat_model),
        ("plan", settings.openai_plan_model),
    ):
        try:
            await client.models.retrieve(model)
            ok(f"{role} model '{model}' available")
        except Exception as exc:
            bad(f"{role} model '{model}' not usable: {type(exc).__name__}")

    print("USDA FoodData Central")
    from .usda import UsdaClient

    usda = UsdaClient(api_key=settings.usda_api_key)
    match = await usda.best_match("rice, white, cooked")
    await usda.aclose()
    if match:
        ok(f"lookup works ({match.description}: {match.per_100g.calories:g} kcal/100g)")
    else:
        warn("lookup failed — meals will fall back to AI per-100g estimates until it works")
    return problems


def main() -> None:
    settings = Settings.from_env()
    problems = asyncio.run(_check(settings))
    if problems:
        print(f"\nPreflight FAILED ({len(problems)} problem(s)).")
        sys.exit(1)
    print("\nPreflight passed.")


if __name__ == "__main__":
    main()
