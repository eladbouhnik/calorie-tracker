"""Replay meals you already logged (and confirmed) through the NEW pipeline, read-only.

Run on the server, from the repo folder, with the bot's .env:

    ~/venv/bin/python scripts/compare_models.py --limit 20
    ~/venv/bin/python scripts/compare_models.py --models gpt-6.1-terra,gpt-6-luna --limit 15

For each recent photo meal it downloads the photo from Telegram, runs one vision
call + the database calorie math, and compares with the calories you confirmed.
Nothing is written to the database. Prints no secrets.
"""
from __future__ import annotations

import argparse
import asyncio
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from calorie_tracker_bot.config import Settings  # noqa: E402
from calorie_tracker_bot.meal_pipeline import NutritionResolver  # noqa: E402
from calorie_tracker_bot.open_food_facts import OpenFoodFactsClient  # noqa: E402
from calorie_tracker_bot.openai_service import OpenAIService  # noqa: E402
from calorie_tracker_bot.repository import SupabaseRepository, _normalize_food_rows  # noqa: E402
from calorie_tracker_bot.usda import UsdaClient  # noqa: E402


def recent_photo_meals(repo: SupabaseRepository, limit: int) -> list[dict]:
    result = (
        repo.client.table("foods")
        .select("id,user_id,name,date,telegram_file_id,food_values(calories)")
        .not_.is_("telegram_file_id", "null")
        .order("date", desc=True)
        .limit(limit)
        .execute()
    )
    return [row for row in _normalize_food_rows(result.data or []) if row.get("telegram_file_id")]


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=15)
    parser.add_argument(
        "--models",
        default="gpt-6.1-terra,gpt-6-luna",
        help="comma-separated vision models to compare on your logged meals",
    )
    args = parser.parse_args()

    settings = Settings.from_env()
    models = [m.strip() for m in args.models.split(",") if m.strip()] or [settings.openai_vision_model]
    # Rough cost per photo from token usage, standard tier (OpenAI pricing page, per 1M tokens).
    prices = {"gpt-6.1-terra": (1.0, 5.0), "gpt-6-luna": (0.10, 0.50), "gpt-6.2-sol": (2.0, 10.0),
              "gpt-5.4-mini": (0.75, 4.50), "gpt-5.4-nano": (0.20, 1.25), "gpt-5.5": (5.0, 30.0)}
    repo = SupabaseRepository(settings.supabase_url, settings.supabase_service_role_key)
    meals = await asyncio.to_thread(recent_photo_meals, repo, args.limit)
    if not meals:
        print("No logged photo meals found.")
        return

    from telegram import Bot

    bot = Bot(settings.telegram_bot_token)
    off = OpenFoodFactsClient(settings.open_food_facts_user_agent, settings.open_food_facts_base_url)
    usda = UsdaClient(settings.usda_api_key)
    resolver = NutritionResolver(usda=usda, off=off)

    users: dict[str, object] = {}
    images: dict[str, bytes] = {}
    async with bot:
        for meal in meals:
            try:
                tg_file = await bot.get_file(meal["telegram_file_id"])
                images[meal["id"]] = bytes(await tg_file.download_as_bytearray())
            except Exception as exc:
                print(f"skip {meal['name']!r}: photo not downloadable ({type(exc).__name__})")

    for model in models:
        ai = OpenAIService(settings.openai_api_key, vision_model=model, chat_model=settings.openai_chat_model,
                           plan_model=settings.openai_plan_model)
        print(f"\n=== vision model: {model} ===")
        print(f"{'meal':32} {'confirmed':>9} {'new':>6} {'diff':>6}  {'sec':>5}  {'$':>7}  sources")
        errors, pct_errors, seconds, costs = [], [], [], []
        for meal in meals:
            image = images.get(meal["id"])
            if image is None:
                continue
            user_id = meal["user_id"]
            if user_id not in users:
                query = repo.client.table("users").select("*").eq("id", user_id).limit(1)
                row = (await asyncio.to_thread(query.execute)).data[0]
                users[user_id] = repo.user_profile_from_row(row)
            confirmed = float((meal.get("food_values") or [{}])[0].get("calories") or 0)
            started = time.perf_counter()
            try:
                items = await ai.identify_meal([(image, "image/jpeg")], users[user_id])
                analysis = await resolver.analyze(items)  # no DB writes
            except Exception as exc:
                print(f"{meal['name'][:32]:32} ERROR {type(exc).__name__}: {str(exc)[:80]}")
                continue
            elapsed = time.perf_counter() - started
            cost = None
            if ai.last_usage and model in prices:
                cost = (ai.last_usage[0] * prices[model][0] + ai.last_usage[1] * prices[model][1]) / 1_000_000
                costs.append(cost)
            cost_text = f"{cost:7.4f}" if cost is not None else "      ?"
            diff = analysis.calories - confirmed
            errors.append(abs(diff))
            seconds.append(elapsed)
            if confirmed:
                pct_errors.append(abs(diff) / confirmed)
            sources = ",".join(sorted({i.nutrition_source for i in analysis.items}))
            print(f"{meal['name'][:32]:32} {confirmed:9.0f} {analysis.calories:6.0f} {diff:+6.0f}  {elapsed:5.1f}  {cost_text}  {sources}")
        if errors:
            print(
                f"-> {len(errors)} meals | median abs error {statistics.median(errors):.0f} kcal"
                f" | median {statistics.median(pct_errors) * 100 if pct_errors else 0:.0f}%"
                f" | mean time {statistics.mean(seconds):.1f}s"
                + (f" | ~${statistics.mean(costs):.4f}/photo (~${statistics.mean(costs) * 1000:.2f} per 1000)" if costs else "")
            )
    await usda.aclose()
    await off.aclose()


if __name__ == "__main__":
    asyncio.run(main())
