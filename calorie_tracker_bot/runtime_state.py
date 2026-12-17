from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from .domain import DietPlan, FoodAnalysis, MealItems
from .onboarding import OnboardingDraft, OnboardingStep


@dataclass
class PendingMeal:
    """A meal waiting for the user's confirmation. Survives restarts (see state_store)."""

    items: MealItems
    analysis: FoodAnalysis
    # Telegram file ids of the photos (re-downloadable; image bytes are never kept or stored).
    telegram_file_ids: list[str] = field(default_factory=list)
    edit_food_id: str | None = None
    consumed_at_override: datetime | None = None

    @property
    def telegram_file_id(self) -> str:
        return self.telegram_file_ids[-1] if self.telegram_file_ids else ""


@dataclass
class RuntimeState:
    # ── Persisted (state_store.PERSISTED_KEYS) ──
    onboarding_drafts: dict[int, OnboardingDraft] = field(default_factory=dict)
    onboarding_steps: dict[int, OnboardingStep] = field(default_factory=dict)
    pending_password: set[int] = field(default_factory=set)
    pending_plans: dict[int, DietPlan] = field(default_factory=dict)
    pending_meals: dict[int, PendingMeal] = field(default_factory=dict)
    abs_done_today: dict[int, date] = field(default_factory=dict)

    # ── In-memory only (short-lived prompts; safe to lose on restart) ──
    pending_suggestion_feedback: dict[int, dict[str, Any]] = field(default_factory=dict)
    pending_weight_entry: set[int] = field(default_factory=set)
    pending_delete: dict[int, str] = field(default_factory=dict)
    pending_text_meal: set[int] = field(default_factory=set)
    # User pressed "add photo": file ids collected so far for that meal.
    pending_photo_groups: dict[int, list[str]] = field(default_factory=dict)
    chat_histories: dict[int, list[dict[str, str]]] = field(default_factory=dict)
    pending_edit_list: dict[int, list[str]] = field(default_factory=dict)
    pending_delete_list: dict[int, list[str]] = field(default_factory=dict)
    admin_view_target: dict[int, int] = field(default_factory=dict)
