from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class Language(StrEnum):
    ENGLISH = "en"
    HEBREW = "he"


class GoalType(StrEnum):
    LOSE_FAT = "lose_fat"
    GAIN_MUSCLE = "gain_muscle"
    MAINTAIN = "maintain"


class Sex(StrEnum):
    MALE = "male"
    FEMALE = "female"


class KosherType(StrEnum):
    MEAT = "meat"
    DAIRY = "dairy"
    PAREVE = "pareve"
    UNKNOWN = "unknown"


class NutritionSource(StrEnum):
    OPEN_FOOD_FACTS = "open_food_facts"
    USDA = "usda"
    AI_ESTIMATE = "ai_estimate"
    MIXED = "mixed"
    MANUAL = "manual"


class UserProfile(BaseModel):
    telegram_id: str
    language: Language
    name: str
    age: int = Field(ge=10, le=120, default=30)
    sex: Sex = Sex.MALE
    height_cm: float = Field(gt=80, lt=260)
    weight_kg: float = Field(gt=25, lt=400)
    goal_type: GoalType = GoalType.MAINTAIN
    goal_rate_kg_per_week: float = Field(ge=0, le=2, default=0.0)
    goal: str = Field(default="Maintain current weight", max_length=500)
    trainings_per_week: int = Field(ge=0, le=14)
    abs_reminder_enabled: bool
    preferences: list[str] = Field(default_factory=list)
    description: str = ""

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Name cannot be empty")
        return value

    @field_validator("preferences", mode="before")
    @classmethod
    def split_preferences(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value


class PlanContent(BaseModel):
    plan_text: str = Field(min_length=10)
    ai_reasoning_summary: str = ""
    allowed_foods: list[str] = Field(default_factory=list)
    preferred_foods: list[str] = Field(default_factory=list)
    restrictions: list[str] = Field(default_factory=list)


class DietPlan(BaseModel):
    daily_calories: int = Field(gt=500, lt=7000)
    protein_g: float = Field(ge=0)
    carbs_g: float = Field(ge=0)
    fat_g: float = Field(ge=0)
    allowed_foods: list[str] = Field(default_factory=list)
    preferred_foods: list[str] = Field(default_factory=list)
    restrictions: list[str] = Field(default_factory=list)
    plan_text: str = Field(min_length=10)
    ai_reasoning_summary: str = Field(default="")


class PlanRevision(BaseModel):
    accepted: bool
    rejection_reason: str = ""
    revised_plan: DietPlan


class FoodItemEstimate(BaseModel):
    name: str
    likely_ingredients: list[str] = Field(default_factory=list)
    estimated_portion_g: float | None = Field(default=None, ge=0)
    confidence: float = Field(ge=0, le=1)


class AnalyzedFoodItem(BaseModel):
    name: str
    likely_ingredients: list[str] = Field(default_factory=list)
    estimated_portion_g: float | None = Field(default=None, ge=0)
    confidence: float = Field(ge=0, le=1)
    portion_assumption: str = ""
    calories_estimate: float = Field(default=0, ge=0)
    protein_g_estimate: float = Field(default=0, ge=0)
    carbs_g_estimate: float = Field(default=0, ge=0)
    fat_g_estimate: float = Field(default=0, ge=0)
    # Where the per-100g numbers came from (usda / open_food_facts / ai_estimate) and which entry.
    nutrition_source: str = ""
    source_label: str = ""


class MealIdentification(BaseModel):
    """Legacy identification shape (kept so old pending rows still load)."""

    visible_items: list[FoodItemEstimate]
    search_terms: list[str] = Field(default_factory=list)
    notes: str = ""


class Per100g(BaseModel):
    """Nutrition per 100 g of the item as eaten. From a database, or the AI's fallback guess."""

    calories: float = Field(ge=0)
    protein_g: float = Field(ge=0)
    carbs_g: float = Field(ge=0)
    fat_g: float = Field(ge=0)
    sugar_g: float = Field(default=0, ge=0)
    fiber_g: float = Field(default=0, ge=0)
    sodium_mg: float = Field(default=0, ge=0)


class MealItem(BaseModel):
    """One food the AI saw. The AI identifies it and its grams — the code computes calories."""

    name: str  # Hebrew display name
    search_term: str  # English, USDA style incl. preparation, e.g. "rice, white, cooked"
    grams: float = Field(ge=0)
    is_packaged: bool = False
    brand: str = ""
    confidence: float = Field(ge=0, le=1)
    # Used only when no database entry is found (or the found one is clearly a wrong match).
    fallback_per_100g: Per100g


class MealItems(BaseModel):
    """Output of the single vision call (and of text parsing / corrections)."""

    meal_name: str
    meal_type: Literal["breakfast", "lunch", "dinner", "snack", "unknown"] = "unknown"
    kosher_type: KosherType = KosherType.UNKNOWN
    items: list[MealItem]
    barcode: str = ""  # digits of a clearly readable barcode, "" if none
    notes: str = ""


class OpenFoodFactsMatch(BaseModel):
    query: str
    product_name: str
    code: str | None = None
    confidence: float = Field(ge=0, le=1)
    nutrition_per_100g: dict[str, float] = Field(default_factory=dict)
    ingredients_text: str = ""
    allergens: list[str] = Field(default_factory=list)
    labels: list[str] = Field(default_factory=list)
    raw: dict[str, Any] = Field(default_factory=dict)


class MicroNutrientEstimate(BaseModel):
    name: str
    amount: float | None = None
    unit: str = ""
    note: str = ""


class SourceMetadata(BaseModel):
    source_names: list[str] = Field(default_factory=list)
    open_food_facts_product_codes: list[str] = Field(default_factory=list)
    open_food_facts_product_names: list[str] = Field(default_factory=list)
    fallback_reason: str = ""
    confidence_notes: str = ""


class FoodAnalysis(BaseModel):
    name: str
    meal_type: Literal["breakfast", "lunch", "dinner", "snack", "unknown"] = "unknown"
    kosher_type: KosherType = KosherType.UNKNOWN
    consumed_at: datetime | None = None
    items: list[AnalyzedFoodItem] = Field(default_factory=list)
    calories: float = Field(ge=0)
    protein_g: float = Field(ge=0)
    carbs_g: float = Field(ge=0)
    fat_g: float = Field(ge=0)
    sugar_g: float = Field(ge=0)
    fiber_g: float = Field(ge=0)
    sodium_mg: float = Field(ge=0)
    vitamins: list[MicroNutrientEstimate] = Field(default_factory=list)
    minerals: list[MicroNutrientEstimate] = Field(default_factory=list)
    serving_size_g: float | None = Field(default=None, ge=0)
    serving_description: str = ""
    confidence: float = Field(ge=0, le=1)
    nutrition_source: NutritionSource
    source_metadata: SourceMetadata = Field(default_factory=SourceMetadata)
    ai_notes: str = ""
    user_remarks: str = ""


class MealOption(BaseModel):
    title: str
    description: str
    calories: float = Field(ge=0)
    protein_g: float = Field(ge=0)
    carbs_g: float = Field(ge=0)
    fat_g: float = Field(ge=0)
    why_it_fits: str


class MealSuggestionResponse(BaseModel):
    options: list[MealOption] = Field(min_length=3, max_length=3)
    remaining_calories_estimate: float = Field(ge=0)
    notes: str = ""


FREE_TEXT_INTENTS = (
    "food_log",       # describes food eaten -> log it
    "show_today",     # "what did I eat today" -> /today
    "show_week",      # "how was my week" -> /week
    "show_stats",     # overall progress / streak / weight trend -> /stats
    "log_weight",     # "I weigh 73.5" -> save weight
    "weight_prompt",  # wants to record weight but gave no number -> /weight
    "suggest_meal",   # "what should I eat" -> /plan_food
    "halavi",         # "can I eat dairy yet" -> /halavi
    "chat",           # a real question / conversation
)


class FreeTextIntent(BaseModel):
    intent: Literal[
        "food_log", "show_today", "show_week", "show_stats", "log_weight",
        "weight_prompt", "suggest_meal", "halavi", "chat",
    ]
    reply: str
    food_identification: MealItems | None = None
    weight_kg: float | None = None
