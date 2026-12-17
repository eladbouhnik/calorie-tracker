from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .domain import DietPlan, FoodAnalysis, GoalType, Sex, UserProfile

logger = logging.getLogger(__name__)


class SupabaseRepository:
    def __init__(self, url: str, service_role_key: str) -> None:
        from supabase import create_client

        self.client = create_client(url, service_role_key)
        logger.info("Supabase client initialized | url_host=%s", _url_host(url))

    def get_user_by_telegram_id(self, telegram_id: str | int) -> dict[str, Any] | None:
        logger.info("Supabase get user by telegram id | telegram_id=%s", telegram_id)
        result = (
            self.client.table("users")
            .select("*")
            .eq("telegram_id", str(telegram_id))
            .limit(1)
            .execute()
        )
        user = result.data[0] if result.data else None
        logger.info(
            "Supabase get user result | telegram_id=%s | found=%s",
            telegram_id,
            bool(user),
        )
        return user

    def upsert_user(self, profile: UserProfile) -> dict[str, Any]:
        logger.info("Supabase upsert user | telegram_id=%s", profile.telegram_id)
        payload = {
            "telegram_id": profile.telegram_id,
            "name": profile.name,
            "language": profile.language.value,
            "age": profile.age,
            "sex": profile.sex.value,
            "height_cm": profile.height_cm,
            "weight_kg": profile.weight_kg,
            "goal": profile.goal,
            "goal_type": profile.goal_type.value,
            "goal_rate_kg_per_week": profile.goal_rate_kg_per_week,
            "num_of_trainings": profile.trainings_per_week,
            "abs_workout": profile.abs_reminder_enabled,
            "preferences": profile.preferences,
            "description": profile.description,
        }
        result = (
            self.client.table("users")
            .upsert(payload, on_conflict="telegram_id")
            .execute()
        )
        row = result.data[0] if result.data else self.get_user_by_telegram_id(profile.telegram_id)
        if not row:
            raise RuntimeError("Failed to upsert user.")
        logger.info("Supabase user upserted | telegram_id=%s | user_id=%s", profile.telegram_id, row["id"])
        return row

    def user_profile_from_row(self, row: dict[str, Any]) -> UserProfile:
        goal_type_raw = row.get("goal_type") or "maintain"
        try:
            goal_type = GoalType(goal_type_raw)
        except ValueError:
            goal_type = GoalType.MAINTAIN

        sex_raw = row.get("sex") or "male"
        try:
            sex = Sex(sex_raw)
        except ValueError:
            sex = Sex.MALE

        goal_rate = float(row.get("goal_rate_kg_per_week") or 0)
        goal_text = row.get("goal") or "Maintain current weight"

        return UserProfile(
            telegram_id=str(row["telegram_id"]),
            language=row.get("language") or "en",
            name=row.get("name") or "User",
            age=int(row.get("age") or 30),
            sex=sex,
            height_cm=float(row.get("height_cm") or 170),
            weight_kg=float(row.get("weight_kg") or 70),
            goal_type=goal_type,
            goal_rate_kg_per_week=goal_rate,
            goal=goal_text,
            trainings_per_week=int(row.get("num_of_trainings") or 0),
            abs_reminder_enabled=bool(row.get("abs_workout")),
            preferences=row.get("preferences") or [],
            description=row.get("description") or "",
        )

    def insert_plan(self, user_id: str, plan: DietPlan) -> dict[str, Any]:
        logger.info("Supabase insert plan | user_id=%s | calories=%s", user_id, plan.daily_calories)
        self.client.table("plans").update({"status": "archived"}).eq("user_id", user_id).eq(
            "status", "active"
        ).execute()
        payload = {
            "user_id": user_id,
            "daily_calories": plan.daily_calories,
            "protein_g": plan.protein_g,
            "carbs_g": plan.carbs_g,
            "fat_g": plan.fat_g,
            "allowed_foods": plan.allowed_foods,
            "preferred_foods": plan.preferred_foods,
            "restrictions": plan.restrictions,
            "plan_text": plan.plan_text,
            "ai_reasoning_summary": plan.ai_reasoning_summary,
            "status": "active",
        }
        result = self.client.table("plans").insert(payload).execute()
        if not result.data:
            raise RuntimeError("Failed to insert plan.")
        plan_row = result.data[0]
        self.client.table("users").update({"plan_id": plan_row["id"]}).eq("id", user_id).execute()
        logger.info("Supabase plan inserted | user_id=%s | plan_id=%s", user_id, plan_row["id"])
        return plan_row

    def get_active_plan(self, user_id: str) -> dict[str, Any] | None:
        logger.info("Supabase get active plan | user_id=%s", user_id)
        result = (
            self.client.table("plans")
            .select("*")
            .eq("user_id", user_id)
            .eq("status", "active")
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        plan = result.data[0] if result.data else None
        logger.info("Supabase active plan result | user_id=%s | found=%s", user_id, bool(plan))
        return plan

    def plan_from_row(self, row: dict[str, Any]) -> DietPlan:
        return DietPlan(
            daily_calories=int(row["daily_calories"]),
            protein_g=float(row.get("protein_g") or 0),
            carbs_g=float(row.get("carbs_g") or 0),
            fat_g=float(row.get("fat_g") or 0),
            allowed_foods=row.get("allowed_foods") or [],
            preferred_foods=row.get("preferred_foods") or [],
            restrictions=row.get("restrictions") or [],
            plan_text=row.get("plan_text") or "",
            ai_reasoning_summary=row.get("ai_reasoning_summary") or "",
        )

    def insert_food_analysis(
        self,
        user_id: str,
        analysis: FoodAnalysis,
        telegram_file_id: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        logger.info(
            "Supabase insert food analysis | user_id=%s | name=%r | calories=%s | source=%s",
            user_id,
            analysis.name,
            analysis.calories,
            analysis.nutrition_source.value,
        )
        food_payload = {
            "user_id": user_id,
            "name": analysis.name,
            "date": (analysis.consumed_at or datetime.utcnow()).isoformat(),
            "meal_type": analysis.meal_type,
            "food_type": analysis.kosher_type.value,
            "serving_description": analysis.serving_description,
            "serving_size_g": analysis.serving_size_g,
            "confidence": analysis.confidence,
            "nutrition_source": analysis.nutrition_source.value,
            "source_metadata": analysis.source_metadata.model_dump(mode="json"),
            "ai_notes": analysis.ai_notes,
            "user_remarks": analysis.user_remarks,
            "telegram_file_id": telegram_file_id,
        }
        food_result = self.client.table("foods").insert(food_payload).execute()
        if not food_result.data:
            raise RuntimeError("Failed to insert food.")
        food = food_result.data[0]
        values_payload = {
            "food_id": food["id"],
            "calories": analysis.calories,
            "protein_g": analysis.protein_g,
            "carbs_g": analysis.carbs_g,
            "fat_g": analysis.fat_g,
            "sugar_g": analysis.sugar_g,
            "fiber_g": analysis.fiber_g,
            "sodium_mg": analysis.sodium_mg,
            "vitamins": [item.model_dump(mode="json") for item in analysis.vitamins],
            "minerals": [item.model_dump(mode="json") for item in analysis.minerals],
            "raw_values": analysis.model_dump(mode="json"),
        }
        values_result = self.client.table("food_values").insert(values_payload).execute()
        if not values_result.data:
            raise RuntimeError("Failed to insert food values.")
        logger.info(
            "Supabase food analysis inserted | user_id=%s | food_id=%s | values_id=%s",
            user_id,
            food["id"],
            values_result.data[0]["id"],
        )
        return food, values_result.data[0]

    def last_food(self, user_id: str) -> dict[str, Any] | None:
        logger.info("Supabase last food | user_id=%s", user_id)
        result = (
            self.client.table("foods")
            .select("*, food_values(*)")
            .eq("user_id", user_id)
            .order("date", desc=True)
            .limit(1)
            .execute()
        )
        rows = _normalize_food_rows(result.data or [])
        food = rows[0] if rows else None
        logger.info("Supabase last food result | user_id=%s | found=%s", user_id, bool(food))
        return food

    def get_food_by_id(self, food_id: str) -> dict[str, Any] | None:
        logger.info("Supabase get food by id | food_id=%s", food_id)
        result = (
            self.client.table("foods")
            .select("*, food_values(*)")
            .eq("id", food_id)
            .limit(1)
            .execute()
        )
        rows = _normalize_food_rows(result.data or [])
        food = rows[0] if rows else None
        logger.info("Supabase get food by id result | food_id=%s | found=%s", food_id, bool(food))
        return food

    def delete_food(self, food_id: str) -> None:
        logger.info("Supabase delete food | food_id=%s", food_id)
        self.client.table("foods").delete().eq("id", food_id).execute()
        logger.info("Supabase food deleted | food_id=%s", food_id)

    def update_food(self, food_id: str, analysis: FoodAnalysis) -> None:
        logger.info("Supabase update food | food_id=%s | calories=%s", food_id, analysis.calories)
        food_payload = {
            "name": analysis.name,
            "date": (analysis.consumed_at or datetime.utcnow()).isoformat(),
            "meal_type": analysis.meal_type,
            "food_type": analysis.kosher_type.value,
            "serving_description": analysis.serving_description,
            "serving_size_g": analysis.serving_size_g,
            "confidence": analysis.confidence,
            "nutrition_source": analysis.nutrition_source.value,
            "source_metadata": analysis.source_metadata.model_dump(mode="json"),
            "ai_notes": analysis.ai_notes,
            "user_remarks": analysis.user_remarks,
            "updated_at": datetime.utcnow().isoformat(),
        }
        self.client.table("foods").update(food_payload).eq("id", food_id).execute()
        values_payload = {
            "calories": analysis.calories,
            "protein_g": analysis.protein_g,
            "carbs_g": analysis.carbs_g,
            "fat_g": analysis.fat_g,
            "sugar_g": analysis.sugar_g,
            "fiber_g": analysis.fiber_g,
            "sodium_mg": analysis.sodium_mg,
            "vitamins": [item.model_dump(mode="json") for item in analysis.vitamins],
            "minerals": [item.model_dump(mode="json") for item in analysis.minerals],
            "raw_values": analysis.model_dump(mode="json"),
            "updated_at": datetime.utcnow().isoformat(),
        }
        self.client.table("food_values").update(values_payload).eq("food_id", food_id).execute()
        logger.info("Supabase food updated | food_id=%s", food_id)

    def latest_meat_meal_at(self, user_id: str) -> datetime | None:
        logger.info("Supabase latest meat meal lookup | user_id=%s", user_id)
        result = (
            self.client.table("foods")
            .select("date")
            .eq("user_id", user_id)
            .eq("food_type", "meat")
            .order("date", desc=True)
            .limit(1)
            .execute()
        )
        if not result.data:
            logger.info("Supabase latest meat meal result | user_id=%s | found=False", user_id)
            return None
        value = result.data[0].get("date")
        if not value:
            return None
        latest = datetime.fromisoformat(value.replace("Z", "+00:00"))
        logger.info("Supabase latest meat meal result | user_id=%s | found=True | date=%s", user_id, latest.isoformat())
        return latest

    def foods_between(self, user_id: str, start_iso: str, end_iso: str) -> list[dict[str, Any]]:
        logger.info("Supabase foods between | user_id=%s | start=%s | end=%s", user_id, start_iso, end_iso)
        result = (
            self.client.table("foods")
            .select("*, food_values(*)")
            .eq("user_id", user_id)
            .gte("date", start_iso)
            .lt("date", end_iso)
            .order("date", desc=False)
            .execute()
        )
        rows = _normalize_food_rows(result.data or [])
        logger.info("Supabase foods between result | user_id=%s | rows=%s", user_id, len(rows))
        return rows

    def recent_foods(self, user_id: str, limit: int = 20) -> list[dict[str, Any]]:
        logger.info("Supabase recent foods | user_id=%s | limit=%s", user_id, limit)
        result = (
            self.client.table("foods")
            .select("*, food_values(*)")
            .eq("user_id", user_id)
            .order("date", desc=True)
            .limit(limit)
            .execute()
        )
        rows = _normalize_food_rows(result.data or [])
        logger.info("Supabase recent foods result | user_id=%s | rows=%s", user_id, len(rows))
        return rows

    def save_meal_suggestion(
        self,
        user_id: str,
        options: list[dict[str, Any]],
        context: dict[str, Any],
    ) -> dict[str, Any]:
        logger.info("Supabase save meal suggestion | user_id=%s | options=%s", user_id, len(options))
        result = (
            self.client.table("meal_suggestions")
            .insert({"user_id": user_id, "options": options, "context": context})
            .execute()
        )
        if not result.data:
            raise RuntimeError("Failed to save meal suggestion.")
        logger.info(
            "Supabase meal suggestion saved | user_id=%s | suggestion_id=%s",
            user_id,
            result.data[0]["id"],
        )
        return result.data[0]

    def save_meal_suggestion_feedback(
        self,
        user_id: str,
        suggestion_id: str,
        feedback_text: str,
        selected_option_index: int | None = None,
    ) -> dict[str, Any]:
        logger.info(
            "Supabase save suggestion feedback | user_id=%s | suggestion_id=%s | selected=%s",
            user_id,
            suggestion_id,
            selected_option_index,
        )
        result = (
            self.client.table("meal_suggestion_feedback")
            .insert(
                {
                    "user_id": user_id,
                    "suggestion_id": suggestion_id,
                    "selected_option_index": selected_option_index,
                    "feedback_text": feedback_text,
                }
            )
            .execute()
        )
        if not result.data:
            raise RuntimeError("Failed to save suggestion feedback.")
        logger.info(
            "Supabase suggestion feedback saved | user_id=%s | feedback_id=%s",
            user_id,
            result.data[0]["id"],
        )
        return result.data[0]

    def recent_suggestion_feedback(self, user_id: str, limit: int = 20) -> list[dict[str, Any]]:
        logger.info("Supabase recent suggestion feedback | user_id=%s | limit=%s", user_id, limit)
        result = (
            self.client.table("meal_suggestion_feedback")
            .select("*")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        )
        rows = result.data or []
        logger.info("Supabase recent suggestion feedback result | user_id=%s | rows=%s", user_id, len(rows))
        return rows

    def upsert_reminder(
        self,
        user_id: str,
        reminder_type: str,
        schedule: str,
        enabled: bool = True,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        logger.info(
            "Supabase upsert reminder | user_id=%s | reminder_type=%s | enabled=%s",
            user_id,
            reminder_type,
            enabled,
        )
        payload = {
            "user_id": user_id,
            "reminder_type": reminder_type,
            "schedule": schedule,
            "enabled": enabled,
            "metadata": metadata or {},
        }
        result = (
            self.client.table("reminders")
            .upsert(payload, on_conflict="user_id,reminder_type")
            .execute()
        )
        if not result.data:
            raise RuntimeError("Failed to upsert reminder.")
        logger.info(
            "Supabase reminder upserted | user_id=%s | reminder_id=%s | reminder_type=%s",
            user_id,
            result.data[0]["id"],
            reminder_type,
        )
        return result.data[0]

    def get_users_for_reminder_restore(self) -> list[dict[str, Any]]:
        """Users with an accepted plan: id, telegram_id, name, abs_workout."""
        logger.info("Supabase get users for reminder restore")
        result = (
            self.client.table("users")
            .select("id,telegram_id,name,abs_workout")
            .filter("plan_id", "not.is", "null")
            .execute()
        )
        rows = result.data or []
        logger.info("Supabase reminder restore users found | count=%s", len(rows))
        return rows

    def list_users(self, limit: int = 50) -> list[dict[str, Any]]:
        logger.info("Supabase list users | limit=%s", limit)
        result = (
            self.client.table("users")
            .select("id,telegram_id,name")
            .order("name")
            .limit(limit)
            .execute()
        )
        rows = result.data or []
        logger.info("Supabase list users result | count=%s", len(rows))
        return rows

    # ── Weight tracking ─────────────────────────────────────────────────────

    def log_weight(self, user_id: str, weight_kg: float, notes: str = "") -> dict[str, Any]:
        logger.info("Supabase log weight | user_id=%s | weight_kg=%s", user_id, weight_kg)
        result = (
            self.client.table("weight_logs")
            .insert({"user_id": user_id, "weight_kg": weight_kg, "notes": notes})
            .execute()
        )
        if not result.data:
            raise RuntimeError("Failed to log weight.")
        logger.info("Supabase weight logged | user_id=%s | id=%s", user_id, result.data[0]["id"])
        return result.data[0]

    def recent_weights(self, user_id: str, limit: int = 30) -> list[dict[str, Any]]:
        logger.info("Supabase recent weights | user_id=%s | limit=%s", user_id, limit)
        result = (
            self.client.table("weight_logs")
            .select("*")
            .eq("user_id", user_id)
            .order("logged_at", desc=True)
            .limit(limit)
            .execute()
        )
        rows = result.data or []
        logger.info("Supabase recent weights result | user_id=%s | rows=%s", user_id, len(rows))
        return rows

    # ── Summaries ────────────────────────────────────────────────────────────

    def daily_macro_totals(self, user_id: str, start_iso: str, end_iso: str) -> dict[str, Any]:
        """Sum macros for foods in the given UTC window. Returns totals dict."""
        return sum_food_totals(self.foods_between(user_id, start_iso, end_iso))

    def day_overview(self, user_id: str, start_iso: str, end_iso: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Totals and the meal rows for one window, from a single query."""
        foods = self.foods_between(user_id, start_iso, end_iso)
        return sum_food_totals(foods), foods

    def count_foods_between(self, user_id: str, start_iso: str, end_iso: str) -> int:
        result = (
            self.client.table("foods")
            .select("id")
            .eq("user_id", user_id)
            .gte("date", start_iso)
            .lt("date", end_iso)
            .limit(1)
            .execute()
        )
        return len(result.data or [])

    def has_weight_between(self, user_id: str, start_iso: str, end_iso: str) -> bool:
        result = (
            self.client.table("weight_logs")
            .select("id")
            .eq("user_id", user_id)
            .gte("logged_at", start_iso)
            .lt("logged_at", end_iso)
            .limit(1)
            .execute()
        )
        return bool(result.data)

    # ── Reminder preferences (reminders.enabled is the on/off switch) ───────

    def get_reminder_settings(self, user_id: str) -> dict[str, bool]:
        result = (
            self.client.table("reminders")
            .select("reminder_type,enabled")
            .eq("user_id", user_id)
            .execute()
        )
        return {row["reminder_type"]: bool(row.get("enabled")) for row in (result.data or [])}

    def set_reminder_enabled(self, user_id: str, reminder_type: str, schedule: str, enabled: bool) -> None:
        logger.info(
            "Supabase set reminder enabled | user_id=%s | reminder_type=%s | enabled=%s",
            user_id,
            reminder_type,
            enabled,
        )
        self.client.table("reminders").upsert(
            {
                "user_id": user_id,
                "reminder_type": reminder_type,
                "schedule": schedule,
                "enabled": enabled,
            },
            on_conflict="user_id,reminder_type",
        ).execute()

    def ensure_reminder_rows(self, user_id: str, defaults: dict[str, tuple[str, bool]]) -> dict[str, bool]:
        """Insert rows for reminder types the user doesn't have yet. Never overwrites a choice."""
        existing = self.get_reminder_settings(user_id)
        missing = [
            {
                "user_id": user_id,
                "reminder_type": reminder_type,
                "schedule": schedule,
                "enabled": enabled,
            }
            for reminder_type, (schedule, enabled) in defaults.items()
            if reminder_type not in existing
        ]
        if missing:
            self.client.table("reminders").insert(missing).execute()
            for row in missing:
                existing[row["reminder_type"]] = row["enabled"]
        return {key: existing[key] for key in defaults}

    # ── Durable conversation state (table bot_state) ─────────────────────────

    def load_all_state(self) -> list[dict[str, Any]]:
        result = self.client.table("bot_state").select("telegram_id,key,value").execute()
        return result.data or []

    def save_state(self, telegram_id: int, key: str, value: Any) -> None:
        self.client.table("bot_state").upsert(
            {
                "telegram_id": str(telegram_id),
                "key": key,
                "value": value,
                "updated_at": datetime.utcnow().isoformat(),
            },
            on_conflict="telegram_id,key",
        ).execute()

    def delete_state(self, telegram_id: int, key: str) -> None:
        self.client.table("bot_state").delete().eq("telegram_id", str(telegram_id)).eq("key", key).execute()

    # ── Health / keep-alive ─────────────────────────────────────────────────

    def ping(self) -> None:
        """Cheapest possible round trip; raises if Supabase does not answer."""
        self.client.table("users").select("id").limit(1).execute()

    def keepalive(self) -> None:
        """Read + write so the free Supabase project registers activity and never pauses."""
        self.ping()
        try:
            self.save_state(0, "keepalive", {"at": datetime.utcnow().isoformat()})
        except Exception as exc:  # bot_state may not exist yet; the read alone still counts
            logger.info("Keepalive write skipped | error=%s", exc)

    def list_admin_telegram_ids(self) -> list[int]:
        result = self.client.table("users").select("telegram_id").eq("is_admin", True).execute()
        return [int(row["telegram_id"]) for row in (result.data or [])]

    def weekly_summary(self, user_id: str, timezone: str) -> list[dict[str, Any]]:
        """Return list of 7 daily dicts (oldest first), each with date + macro totals.

        One query for the whole week, grouped locally (was 7 sequential queries).
        """
        tz = ZoneInfo(timezone)
        today = datetime.now(tz).date()
        first_day = today - timedelta(days=6)
        week_start = datetime(first_day.year, first_day.month, first_day.day, tzinfo=tz)
        week_end = datetime(today.year, today.month, today.day, tzinfo=tz) + timedelta(days=1)
        foods = self.foods_between(user_id, week_start.isoformat(), week_end.isoformat())
        return group_daily_totals(foods, tz, first_day, days=7)

    def all_time_stats(self, user_id: str, timezone: str) -> dict[str, Any]:
        """Return aggregate stats for all-time summary."""
        tz = ZoneInfo(timezone)
        logger.info("Supabase all_time_stats | user_id=%s", user_id)

        foods = self.recent_foods(user_id, limit=2000)
        weights = self.recent_weights(user_id, limit=200)

        if not foods:
            return {"has_data": False}

        total_calories = sum(
            float((fv.get("calories") or 0))
            for f in foods
            for fv in (f.get("food_values") or [])
        )
        dates_with_meals: set[str] = set()
        for f in foods:
            raw_date = f.get("date", "")
            if raw_date:
                try:
                    d = datetime.fromisoformat(raw_date.replace("Z", "+00:00")).astimezone(tz)
                    dates_with_meals.add(d.date().isoformat())
                except ValueError:
                    pass

        days_tracked = len(dates_with_meals)
        avg_daily_calories = round(total_calories / days_tracked) if days_tracked else 0

        # Streak
        today = datetime.now(tz).date()
        current_streak = 0
        for offset in range(0, 365):
            day = (today - timedelta(days=offset)).isoformat()
            if day in dates_with_meals:
                current_streak += 1
            else:
                break

        # Weight
        weight_start = None
        weight_current = None
        if weights:
            sorted_w = sorted(weights, key=lambda x: x["logged_at"])
            weight_start = float(sorted_w[0]["weight_kg"])
            weight_current = float(sorted_w[-1]["weight_kg"])

        tracking_since = None
        if foods:
            raw = foods[-1].get("date") or ""
            if raw:
                try:
                    tracking_since = datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(tz).date().isoformat()
                except ValueError:
                    pass

        return {
            "has_data": True,
            "total_meals": len(foods),
            "days_tracked": days_tracked,
            "avg_daily_calories": avg_daily_calories,
            "tracking_since": tracking_since,
            "current_streak": current_streak,
            "weight_start": weight_start,
            "weight_current": weight_current,
        }


_TOTAL_KEYS = ("calories", "protein_g", "carbs_g", "fat_g", "sugar_g", "fiber_g", "sodium_mg")


def sum_food_totals(foods: list[dict[str, Any]]) -> dict[str, Any]:
    totals: dict[str, float] = {key: 0.0 for key in _TOTAL_KEYS}
    for food in foods:
        for fv in (food.get("food_values") or []):
            for key in totals:
                totals[key] += float(fv.get(key) or 0)
    return {"meals": len(foods), **{k: round(v, 1) for k, v in totals.items()}}


def group_daily_totals(foods: list[dict[str, Any]], tz: ZoneInfo, first_day: Any, days: int) -> list[dict[str, Any]]:
    buckets: dict[str, list[dict[str, Any]]] = {
        (first_day + timedelta(days=offset)).isoformat(): [] for offset in range(days)
    }
    for food in foods:
        raw = food.get("date") or ""
        try:
            local_day = datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(tz).date().isoformat()
        except ValueError:
            continue
        if local_day in buckets:
            buckets[local_day].append(food)
    return [{"date": day, **sum_food_totals(rows)} for day, rows in buckets.items()]


class AsyncRepository:
    """Runs every Supabase call in a worker thread so one slow query can't freeze the bot.

    Also reports each call's outcome to the health monitor. Pure helpers that
    don't touch the network are passed through unchanged.
    """

    _PURE = {"user_profile_from_row", "plan_from_row"}

    def __init__(self, repo: SupabaseRepository, health: Any = None, timeout_seconds: float = 30) -> None:
        self._repo = repo
        self._health = health
        self._timeout = timeout_seconds

    @property
    def sync(self) -> SupabaseRepository:
        return self._repo

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._repo, name)
        if name in self._PURE or not callable(attr):
            return attr

        async def call(*args: Any, **kwargs: Any) -> Any:
            try:
                result = await asyncio.wait_for(
                    asyncio.to_thread(attr, *args, **kwargs), timeout=self._timeout
                )
            except Exception as exc:
                if self._health is not None and _is_connectivity_error(exc):
                    self._health.record_failure("supabase", exc)
                raise
            if self._health is not None:
                self._health.record_success("supabase")
            return result

        call.__name__ = name
        return call


def _is_connectivity_error(exc: BaseException) -> bool:
    """Network/timeouts/5xx count as 'Supabase down'; a bad query does not."""
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, ConnectionError, OSError)):
        return True
    name = type(exc).__name__.lower()
    if any(word in name for word in ("connect", "timeout", "network", "remoteprotocol", "readerror")):
        return True
    code = getattr(exc, "code", None)
    try:
        return code is not None and int(code) >= 500
    except (TypeError, ValueError):
        return False


def _url_host(url: str) -> str:
    return url.replace("https://", "").replace("http://", "").split("/", 1)[0]


def _normalize_food_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # PostgREST returns singular 1-to-1 embeds as a dict, not a list.
    # food_values has UNIQUE on food_id → PostgREST returns dict, not [dict].
    # Normalize to always be a list so callers can iterate uniformly.
    for row in rows:
        fv = row.get("food_values")
        if isinstance(fv, dict):
            row["food_values"] = [fv]
        elif fv is None:
            row["food_values"] = []
    return rows
