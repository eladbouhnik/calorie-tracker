"""Turns the AI's item list into a FoodAnalysis by looking every item up in parallel."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any

from .barcode import pick_barcode
from .domain import FoodAnalysis, MealItem, MealItems, OpenFoodFactsMatch
from .meal_calc import SOURCE_OFF, SOURCE_USDA, Candidate, ResolvedItem, build_analysis, choose
from .open_food_facts import match_per_100g

logger = logging.getLogger(__name__)


class NutritionResolver:
    def __init__(self, usda: Any, off: Any) -> None:
        self.usda = usda
        self.off = off

    async def analyze(
        self,
        meal: MealItems,
        *,
        decoded_barcode: str | None = None,
        consumed_at: datetime | None = None,
        user_remarks: str = "",
    ) -> FoodAnalysis:
        barcode = pick_barcode(decoded_barcode, meal.barcode)
        barcode_product: OpenFoodFactsMatch | None = None
        if barcode:
            barcode_product = await _safe(self.off.get_product(barcode), "off_barcode")
        barcode_index = _barcode_target(meal.items) if barcode_product else None

        resolved = await asyncio.gather(
            *[
                self._resolve(item, barcode_product if index == barcode_index else None)
                for index, item in enumerate(meal.items)
            ]
        )
        analysis = build_analysis(meal, list(resolved), consumed_at=consumed_at, user_remarks=user_remarks)
        logger.info(
            "Meal resolved | items=%s | sources=%s | barcode=%s | calories=%s",
            len(resolved),
            [r.source for r in resolved],
            bool(barcode_product),
            analysis.calories,
        )
        return analysis

    async def _resolve(self, item: MealItem, barcode_product: OpenFoodFactsMatch | None) -> ResolvedItem:
        if barcode_product is not None:
            per_100g = match_per_100g(barcode_product)
            if per_100g is not None:
                return choose(
                    item,
                    [Candidate(SOURCE_OFF, barcode_product.product_name, per_100g, barcode_product.code or "", exact=True)],
                )

        if item.is_packaged:
            query = f"{item.brand} {item.search_term}".strip()
            off_match, usda_match = await asyncio.gather(
                _safe(self.off.search_best_match(query), "off_search"),
                _safe(self.usda.best_match(item.search_term), "usda"),
            )
            return choose(item, [_off_candidate(off_match), _usda_candidate(usda_match)])

        usda_match = await _safe(self.usda.best_match(item.search_term), "usda")
        return choose(item, [_usda_candidate(usda_match)])


def _barcode_target(items: list[MealItem]) -> int | None:
    """Which item the scanned product belongs to: the packaged one, or the only one."""
    for index, item in enumerate(items):
        if item.is_packaged:
            return index
    if len(items) == 1:
        return 0
    return None


def _off_candidate(match: OpenFoodFactsMatch | None) -> Candidate | None:
    if match is None or match.confidence < 0.6:
        return None
    per_100g = match_per_100g(match)
    if per_100g is None:
        return None
    return Candidate(SOURCE_OFF, match.product_name, per_100g, match.code or "")


def _usda_candidate(match: Any) -> Candidate | None:
    if match is None:
        return None
    return Candidate(SOURCE_USDA, match.description, match.per_100g, str(match.fdc_id))


async def _safe(coro: Any, what: str) -> Any:
    try:
        return await coro
    except Exception as exc:
        logger.warning("Nutrition lookup failed | source=%s | error=%s", what, type(exc).__name__)
        return None
