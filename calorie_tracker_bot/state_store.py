"""Saves conversation state to Supabase (table ``bot_state``) so a restart loses nothing.

Persisted per user: the meal waiting for confirmation, "abs already done today",
onboarding progress (incl. the password step) and a plan waiting for approval.
Writes are best-effort: if Supabase is down the bot keeps working from memory and
the failure is logged (and counted by the health monitor).
"""
from __future__ import annotations

import logging
from dataclasses import asdict
from datetime import date, datetime
from typing import Any

from .domain import DietPlan, FoodAnalysis, Language, MealItems
from .onboarding import OnboardingDraft, OnboardingStep
from .runtime_state import PendingMeal, RuntimeState

logger = logging.getLogger(__name__)

KEY_PENDING_MEAL = "pending_meal"
KEY_ABS_DONE = "abs_done"
KEY_ONBOARDING = "onboarding"
KEY_PENDING_PLAN = "pending_plan"
PASSWORD_STEP = "__password__"


# ── (de)serialization — pure functions, unit tested ─────────────────────────

def pending_meal_to_json(meal: PendingMeal) -> dict[str, Any]:
    return {
        "items": meal.items.model_dump(mode="json"),
        "analysis": meal.analysis.model_dump(mode="json"),
        "telegram_file_ids": list(meal.telegram_file_ids),
        "edit_food_id": meal.edit_food_id,
        "consumed_at_override": meal.consumed_at_override.isoformat() if meal.consumed_at_override else None,
    }


def pending_meal_from_json(value: dict[str, Any]) -> PendingMeal:
    override = value.get("consumed_at_override")
    return PendingMeal(
        items=MealItems.model_validate(value["items"]),
        analysis=FoodAnalysis.model_validate(value["analysis"]),
        telegram_file_ids=list(value.get("telegram_file_ids") or []),
        edit_food_id=value.get("edit_food_id"),
        consumed_at_override=datetime.fromisoformat(override) if override else None,
    )


def onboarding_to_json(draft: OnboardingDraft | None, step: OnboardingStep | None, password: bool) -> dict[str, Any]:
    if password:
        return {"step": PASSWORD_STEP}
    data = asdict(draft) if draft else {}
    data["language"] = str(data.get("language") or Language.HEBREW.value)
    return {"step": step.value if step else None, "draft": data}


def apply_onboarding_json(state: RuntimeState, telegram_id: int, value: dict[str, Any]) -> None:
    step = value.get("step")
    if step == PASSWORD_STEP:
        state.pending_password.add(telegram_id)
        return
    if not step:
        return
    raw = dict(value.get("draft") or {})
    raw["language"] = Language(raw.get("language") or Language.HEBREW.value)
    known = set(OnboardingDraft.__dataclass_fields__)
    draft = OnboardingDraft(**{k: v for k, v in raw.items() if k in known})
    state.onboarding_drafts[telegram_id] = draft
    state.onboarding_steps[telegram_id] = OnboardingStep(step)


class StateStore:
    def __init__(self, repo: Any, state: RuntimeState, today_fn: Any = date.today) -> None:
        self.repo = repo  # AsyncRepository
        self.state = state
        self.today_fn = today_fn  # "today" in the app's timezone, not the server's

    async def load(self) -> int:
        """Load everything into memory at startup. Returns rows loaded."""
        rows = await self.repo.load_all_state()
        loaded = 0
        today = self.today_fn()
        for row in rows:
            try:
                telegram_id = int(row["telegram_id"])
                key, value = row["key"], row["value"]
                if telegram_id == 0:
                    continue  # keep-alive row
                if key == KEY_PENDING_MEAL:
                    self.state.pending_meals[telegram_id] = pending_meal_from_json(value)
                elif key == KEY_ABS_DONE:
                    done = date.fromisoformat(value["date"])
                    if done == today:
                        self.state.abs_done_today[telegram_id] = done
                elif key == KEY_ONBOARDING:
                    apply_onboarding_json(self.state, telegram_id, value)
                elif key == KEY_PENDING_PLAN:
                    self.state.pending_plans[telegram_id] = DietPlan.model_validate(value)
                else:
                    continue
                loaded += 1
            except Exception as exc:
                logger.warning("Skipping unreadable state row | key=%s | error=%s", row.get("key"), exc)
        logger.info("Conversation state restored | rows=%s", loaded)
        return loaded

    async def pending_meal(self, telegram_id: int) -> None:
        meal = self.state.pending_meals.get(telegram_id)
        await self._write(telegram_id, KEY_PENDING_MEAL, pending_meal_to_json(meal) if meal else None)

    async def abs_done(self, telegram_id: int) -> None:
        done = self.state.abs_done_today.get(telegram_id)
        await self._write(telegram_id, KEY_ABS_DONE, {"date": done.isoformat()} if done else None)

    async def onboarding(self, telegram_id: int) -> None:
        password = telegram_id in self.state.pending_password
        step = self.state.onboarding_steps.get(telegram_id)
        draft = self.state.onboarding_drafts.get(telegram_id)
        value = onboarding_to_json(draft, step, password) if (password or step) else None
        await self._write(telegram_id, KEY_ONBOARDING, value)

    async def pending_plan(self, telegram_id: int) -> None:
        plan = self.state.pending_plans.get(telegram_id)
        await self._write(telegram_id, KEY_PENDING_PLAN, plan.model_dump(mode="json") if plan else None)

    async def _write(self, telegram_id: int, key: str, value: Any) -> None:
        try:
            if value is None:
                await self.repo.delete_state(telegram_id, key)
            else:
                await self.repo.save_state(telegram_id, key, value)
        except Exception as exc:
            logger.warning(
                "State persist failed (kept in memory) | telegram_id=%s | key=%s | error=%s",
                telegram_id,
                key,
                type(exc).__name__,
            )
