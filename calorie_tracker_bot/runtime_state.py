from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from .domain import DietPlan, FoodAnalysis, MealIdentification, OpenFoodFactsMatch
from .onboarding import OnboardingDraft, OnboardingStep


@dataclass
class PendingMeal:
    identification: MealIdentification
    analysis: FoodAnalysis
    open_food_facts_matches: list[OpenFoodFactsMatch]
    telegram_file_id: str
    image_bytes: bytes
    mime_type: str
    edit_food_id: str | None = None


@dataclass
class RuntimeState:
    onboarding_drafts: dict[int, OnboardingDraft] = field(default_factory=dict)
    onboarding_steps: dict[int, OnboardingStep] = field(default_factory=dict)
    pending_plans: dict[int, DietPlan] = field(default_factory=dict)
    pending_meals: dict[int, PendingMeal] = field(default_factory=dict)
    pending_suggestion_feedback: dict[int, dict[str, Any]] = field(default_factory=dict)
    pending_weight_entry: set[int] = field(default_factory=set)
    pending_delete: dict[int, str] = field(default_factory=dict)
    pending_text_meal: set[int] = field(default_factory=set)
    pending_photo_groups: dict[int, list[tuple[bytes, str, str]]] = field(default_factory=dict)
    chat_histories: dict[int, list[dict[str, str]]] = field(default_factory=dict)
    abs_done_today: dict[int, date] = field(default_factory=dict)
    pending_meal_dates: dict[int, "datetime"] = field(default_factory=dict)
    pending_password: set[int] = field(default_factory=set)
    pending_edit_list: dict[int, list[str]] = field(default_factory=dict)
    pending_delete_list: dict[int, list[str]] = field(default_factory=dict)
    last_meal_date: dict[int, date] = field(default_factory=dict)
    admin_view_target: dict[int, int] = field(default_factory=dict)
