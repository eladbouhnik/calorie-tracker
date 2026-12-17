"""Calorie math. Deterministic: grams x per-100g values -> totals.

The AI only says *what* is on the plate and *how many grams*. Calories and macros
come from a nutrition database (USDA / Open Food Facts) whenever a plausible entry
exists; the AI's own per-100g guess is used only as a fallback.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .domain import (
    AnalyzedFoodItem,
    FoodAnalysis,
    MealItem,
    MealItems,
    NutritionSource,
    Per100g,
    SourceMetadata,
)

SOURCE_USDA = "usda"
SOURCE_OFF = "open_food_facts"
SOURCE_AI = "ai_estimate"

# A database hit whose calories differ from the AI's per-100g guess by more than this
# factor is almost always a wrong match (e.g. "rice" -> raw dry rice, 365 vs 130 kcal).
PLAUSIBILITY_RATIO = 2.2
# Below this many kcal/100g the ratio test is meaningless (water, coffee, leafy greens).
_LOW_CALORIE_FLOOR = 40


@dataclass(frozen=True)
class Candidate:
    source: str  # SOURCE_USDA or SOURCE_OFF
    label: str  # the database entry's name
    per_100g: Per100g
    ref: str = ""  # fdc id / barcode
    exact: bool = False  # barcode match: trust it even if it disagrees with the AI guess


@dataclass(frozen=True)
class ResolvedItem:
    item: MealItem
    per_100g: Per100g
    source: str
    label: str
    ref: str = ""
    rejected_label: str = ""  # a database hit we refused as implausible


def is_plausible(candidate: Per100g, ai_guess: Per100g) -> bool:
    high = max(candidate.calories, ai_guess.calories)
    if high < _LOW_CALORIE_FLOOR:
        return True
    low = min(candidate.calories, ai_guess.calories)
    if low <= 0:
        return False
    return high / low <= PLAUSIBILITY_RATIO


def choose(item: MealItem, candidates: list[Candidate | None]) -> ResolvedItem:
    """First plausible candidate wins (callers order them by preference)."""
    rejected = ""
    for candidate in candidates:
        if candidate is None:
            continue
        if candidate.exact or is_plausible(candidate.per_100g, item.fallback_per_100g):
            return ResolvedItem(
                item=item,
                per_100g=candidate.per_100g,
                source=candidate.source,
                label=candidate.label,
                ref=candidate.ref,
                rejected_label=rejected,
            )
        rejected = rejected or candidate.label
    return ResolvedItem(
        item=item,
        per_100g=item.fallback_per_100g,
        source=SOURCE_AI,
        label="",
        rejected_label=rejected,
    )


def scale(per_100g: Per100g, grams: float) -> dict[str, float]:
    factor = max(0.0, grams) / 100.0
    return {
        "calories": per_100g.calories * factor,
        "protein_g": per_100g.protein_g * factor,
        "carbs_g": per_100g.carbs_g * factor,
        "fat_g": per_100g.fat_g * factor,
        "sugar_g": per_100g.sugar_g * factor,
        "fiber_g": per_100g.fiber_g * factor,
        "sodium_mg": per_100g.sodium_mg * factor,
    }


def overall_source(sources: list[str]) -> NutritionSource:
    unique = set(sources)
    if not unique or unique == {SOURCE_AI}:
        return NutritionSource.AI_ESTIMATE
    if unique == {SOURCE_USDA}:
        return NutritionSource.USDA
    if unique == {SOURCE_OFF}:
        return NutritionSource.OPEN_FOOD_FACTS
    return NutritionSource.MIXED


def build_analysis(
    meal: MealItems,
    resolved: list[ResolvedItem],
    consumed_at: datetime | None = None,
    user_remarks: str = "",
) -> FoodAnalysis:
    totals = {key: 0.0 for key in ("calories", "protein_g", "carbs_g", "fat_g", "sugar_g", "fiber_g", "sodium_mg")}
    items: list[AnalyzedFoodItem] = []
    weighted_confidence = 0.0
    total_grams = 0.0

    for entry in resolved:
        values = scale(entry.per_100g, entry.item.grams)
        for key in totals:
            totals[key] += values[key]
        # Database-backed numbers are more trustworthy than the AI's own guess.
        confidence = entry.item.confidence * (1.0 if entry.source != SOURCE_AI else 0.8)
        weighted_confidence += confidence * max(values["calories"], 1.0)
        total_grams += entry.item.grams
        items.append(
            AnalyzedFoodItem(
                name=entry.item.name,
                estimated_portion_g=round(entry.item.grams, 1),
                confidence=round(entry.item.confidence, 2),
                portion_assumption=entry.label,
                calories_estimate=round(values["calories"]),
                protein_g_estimate=round(values["protein_g"], 1),
                carbs_g_estimate=round(values["carbs_g"], 1),
                fat_g_estimate=round(values["fat_g"], 1),
                nutrition_source=entry.source,
                source_label=entry.label,
            )
        )

    calorie_weight = sum(max(i.calories_estimate, 1.0) for i in items) or 1.0
    confidence = weighted_confidence / calorie_weight if items else 0.0
    sources = [entry.source for entry in resolved]
    fallback_items = [entry.item.name for entry in resolved if entry.source == SOURCE_AI]
    rejected = [entry.rejected_label for entry in resolved if entry.rejected_label]

    return FoodAnalysis(
        name=meal.meal_name or (resolved[0].item.name if resolved else "ארוחה"),
        meal_type=meal.meal_type,
        kosher_type=meal.kosher_type,
        consumed_at=consumed_at,
        items=items,
        calories=round(totals["calories"]),
        protein_g=round(totals["protein_g"], 1),
        carbs_g=round(totals["carbs_g"], 1),
        fat_g=round(totals["fat_g"], 1),
        sugar_g=round(totals["sugar_g"], 1),
        fiber_g=round(totals["fiber_g"], 1),
        sodium_mg=round(totals["sodium_mg"]),
        serving_size_g=round(total_grams, 1) if total_grams else None,
        serving_description=f"~{total_grams:.0f}g" if total_grams else "",
        confidence=round(min(1.0, max(0.0, confidence)), 2),
        nutrition_source=overall_source(sources),
        source_metadata=SourceMetadata(
            source_names=sorted(set(sources)),
            open_food_facts_product_codes=[e.ref for e in resolved if e.source == SOURCE_OFF and e.ref],
            open_food_facts_product_names=[e.label for e in resolved if e.source == SOURCE_OFF],
            fallback_reason=(
                "AI per-100g estimate used for: " + ", ".join(fallback_items) if fallback_items else ""
            ),
            confidence_notes=("Rejected implausible matches: " + ", ".join(rejected)) if rejected else "",
        ),
        ai_notes=meal.notes,
        user_remarks=user_remarks,
    )


def items_from_saved_analysis(analysis: FoodAnalysis) -> MealItems:
    """Rebuild an editable item list from a meal that is already saved.

    Each item keeps its saved numbers (as its per-100g fallback, with no search term)
    so an edit only changes what the user's correction actually touches.
    """
    items: list[MealItem] = []
    for saved in analysis.items:
        grams = float(saved.estimated_portion_g or 0) or 100.0
        items.append(
            MealItem(
                name=saved.name,
                search_term="",
                grams=grams,
                confidence=saved.confidence,
                fallback_per_100g=_per_100g_from_totals(
                    grams, saved.calories_estimate, saved.protein_g_estimate, saved.carbs_g_estimate, saved.fat_g_estimate
                ),
            )
        )
    if not items:
        grams = float(analysis.serving_size_g or 0) or 100.0
        per_100g = _per_100g_from_totals(grams, analysis.calories, analysis.protein_g, analysis.carbs_g, analysis.fat_g)
        factor = 100.0 / grams
        per_100g = per_100g.model_copy(
            update={
                "sugar_g": analysis.sugar_g * factor,
                "fiber_g": analysis.fiber_g * factor,
                "sodium_mg": analysis.sodium_mg * factor,
            }
        )
        items.append(
            MealItem(
                name=analysis.name,
                search_term="",
                grams=grams,
                confidence=analysis.confidence,
                fallback_per_100g=per_100g,
            )
        )
    return MealItems(
        meal_name=analysis.name,
        meal_type=analysis.meal_type,
        kosher_type=analysis.kosher_type,
        items=items,
        notes="",
    )


def _per_100g_from_totals(grams: float, calories: float, protein: float, carbs: float, fat: float) -> Per100g:
    factor = 100.0 / grams if grams else 1.0
    return Per100g(
        calories=max(0.0, calories * factor),
        protein_g=max(0.0, protein * factor),
        carbs_g=max(0.0, carbs * factor),
        fat_g=max(0.0, fat * factor),
    )
