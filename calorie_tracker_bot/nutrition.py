from __future__ import annotations

from dataclasses import dataclass
from typing import Any


NUTRIENT_KEYS = {
    # Per-100g only. "energy-kcal_serving" used to be listed here, which scaled a
    # per-serving number as if it were per 100 g.
    "calories": ("energy-kcal_100g", "energy-kcal"),
    "protein_g": ("proteins_100g", "proteins"),
    "carbs_g": ("carbohydrates_100g", "carbohydrates"),
    "fat_g": ("fat_100g", "fat"),
    "sugar_g": ("sugars_100g", "sugars"),
    "fiber_g": ("fiber_100g", "fiber"),
    "sodium_g": ("sodium_100g", "sodium"),
}


@dataclass(frozen=True)
class NutrientTotals:
    calories: float = 0
    protein_g: float = 0
    carbs_g: float = 0
    fat_g: float = 0
    sugar_g: float = 0
    fiber_g: float = 0
    sodium_mg: float = 0

    def as_dict(self) -> dict[str, float]:
        return {
            "calories": self.calories,
            "protein_g": self.protein_g,
            "carbs_g": self.carbs_g,
            "fat_g": self.fat_g,
            "sugar_g": self.sugar_g,
            "fiber_g": self.fiber_g,
            "sodium_mg": self.sodium_mg,
        }


def extract_nutrition_per_100g(nutriments: dict[str, Any]) -> dict[str, float]:
    extracted: dict[str, float] = {}
    for target, aliases in NUTRIENT_KEYS.items():
        value = _first_numeric(nutriments, aliases)
        if value is not None:
            extracted[target] = value
    if "calories" not in extracted:
        kj = _first_numeric(nutriments, ("energy-kj_100g", "energy_100g"))
        if kj is not None:
            extracted["calories"] = round(kj / 4.184, 1)
    if "sodium_g" in extracted:
        extracted["sodium_mg"] = extracted.pop("sodium_g") * 1000
    return extracted


def scale_per_100g(per_100g: dict[str, float], grams: float | None) -> NutrientTotals:
    if not grams or grams <= 0:
        grams = 100
    factor = grams / 100
    return NutrientTotals(
        calories=round(per_100g.get("calories", 0) * factor, 1),
        protein_g=round(per_100g.get("protein_g", 0) * factor, 1),
        carbs_g=round(per_100g.get("carbs_g", 0) * factor, 1),
        fat_g=round(per_100g.get("fat_g", 0) * factor, 1),
        sugar_g=round(per_100g.get("sugar_g", 0) * factor, 1),
        fiber_g=round(per_100g.get("fiber_g", 0) * factor, 1),
        sodium_mg=round(per_100g.get("sodium_mg", 0) * factor, 1),
    )


def _first_numeric(source: dict[str, Any], keys: tuple[str, ...]) -> float | None:
    for key in keys:
        value = source.get(key)
        if value is None:
            continue
        try:
            return float(value)
        except (TypeError, ValueError):
            continue
    return None
