"""USDA FoodData Central client — per-100g nutrition for regular (non-packaged) food.

Only the curated datasets are searched (Foundation + SR Legacy): their values are
per 100 g of the described food, which is exactly what the calorie math needs.
Free API key: https://api.data.gov/signup (DEMO_KEY works but is heavily rate-limited).
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx

from .domain import Per100g

logger = logging.getLogger(__name__)

BASE_URL = "https://api.nal.usda.gov/fdc/v1"

# FoodData Central nutrient numbers (stable across datasets).
_ENERGY_KCAL = {"208", "957", "958"}  # Energy; Atwater general; Atwater specific
_NUTRIENT_NUMBERS = {
    "203": "protein_g",
    "204": "fat_g",
    "205": "carbs_g",
    "269": "sugar_g",
    "291": "fiber_g",
    "307": "sodium_mg",
}
_ENERGY_IDS = {1008, 2047, 2048}
_NUTRIENT_IDS = {
    1003: "protein_g",
    1004: "fat_g",
    1005: "carbs_g",
    2000: "sugar_g",
    1079: "fiber_g",
    1093: "sodium_mg",
}


@dataclass(frozen=True)
class UsdaMatch:
    fdc_id: int
    description: str
    data_type: str
    per_100g: Per100g


class UsdaClient:
    def __init__(
        self,
        api_key: str = "DEMO_KEY",
        timeout_seconds: float = 10,
        cache_ttl_seconds: float = 24 * 3600,
        cache_max_size: int = 512,
        base_url: str = BASE_URL,
    ) -> None:
        self.api_key = api_key or "DEMO_KEY"
        self.timeout_seconds = timeout_seconds
        self.base_url = base_url.rstrip("/")
        self._cache: dict[str, tuple[UsdaMatch | None, float]] = {}
        self._cache_ttl = cache_ttl_seconds
        self._cache_max = cache_max_size
        self._client: httpx.AsyncClient | None = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=self.timeout_seconds)
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()

    async def best_match(self, query: str) -> UsdaMatch | None:
        key = query.strip().lower()
        if not key:
            return None
        cached = self._cache.get(key)
        if cached and time.time() - cached[1] < self._cache_ttl:
            return cached[0]

        started = time.perf_counter()
        params = {
            "api_key": self.api_key,
            "query": key,
            "dataType": "Foundation,SR Legacy",
            "pageSize": 8,
        }
        try:
            response = await self._http().get(f"{self.base_url}/foods/search", params=params)
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:
            logger.warning(
                "USDA search failed | query=%r | error=%s | elapsed_ms=%s",
                key,
                type(exc).__name__,
                int((time.perf_counter() - started) * 1000),
            )
            return None  # not cached: a network blip shouldn't stick for a day

        match = pick_best(payload.get("foods") or [], key)
        logger.info(
            "USDA search | query=%r | match=%r | kcal_100g=%s | elapsed_ms=%s",
            key,
            match.description if match else None,
            match.per_100g.calories if match else None,
            int((time.perf_counter() - started) * 1000),
        )
        if len(self._cache) >= self._cache_max:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = (match, time.time())
        return match


def pick_best(foods: list[dict[str, Any]], query: str) -> UsdaMatch | None:
    """First result (USDA's relevance order) that has usable energy data.

    Ties broken toward descriptions sharing more words with the query, so
    "rice, white, cooked" doesn't land on "Rice flour".
    """
    query_words = _words(query)
    candidates: list[tuple[float, int, UsdaMatch]] = []
    for rank, food in enumerate(foods):
        per_100g = parse_nutrients(food.get("foodNutrients") or [])
        if per_100g is None:
            continue
        description = str(food.get("description") or "")
        overlap = len(query_words & _words(description)) / max(1, len(query_words))
        score = overlap - rank * 0.05
        candidates.append(
            (
                score,
                -rank,
                UsdaMatch(
                    fdc_id=int(food.get("fdcId") or 0),
                    description=description,
                    data_type=str(food.get("dataType") or ""),
                    per_100g=per_100g,
                ),
            )
        )
    if not candidates:
        return None
    candidates.sort(key=lambda c: (c[0], c[1]), reverse=True)
    return candidates[0][2]


def parse_nutrients(nutrients: list[dict[str, Any]]) -> Per100g | None:
    values: dict[str, float] = {}
    energy: float | None = None
    for nutrient in nutrients:
        number = str(nutrient.get("nutrientNumber") or nutrient.get("number") or "")
        nutrient_id = nutrient.get("nutrientId") or nutrient.get("id")
        unit = str(nutrient.get("unitName") or "").upper()
        value = nutrient.get("value", nutrient.get("amount"))
        if value is None:
            continue
        try:
            value = float(value)
        except (TypeError, ValueError):
            continue
        if (number in _ENERGY_KCAL or nutrient_id in _ENERGY_IDS) and unit == "KCAL":
            # Prefer the classic "Energy" (208) when several are present.
            if energy is None or number == "208" or nutrient_id == 1008:
                energy = value
            continue
        key = _NUTRIENT_NUMBERS.get(number) or _NUTRIENT_IDS.get(nutrient_id)  # type: ignore[arg-type]
        if key and key not in values:
            if key == "sodium_mg" and unit == "G":
                value *= 1000
            values[key] = value

    if energy is None:
        if not any(k in values for k in ("protein_g", "carbs_g", "fat_g")):
            return None
        energy = 4 * values.get("protein_g", 0) + 4 * values.get("carbs_g", 0) + 9 * values.get("fat_g", 0)
    return Per100g(
        calories=round(energy, 1),
        protein_g=round(values.get("protein_g", 0), 2),
        carbs_g=round(values.get("carbs_g", 0), 2),
        fat_g=round(values.get("fat_g", 0), 2),
        sugar_g=round(values.get("sugar_g", 0), 2),
        fiber_g=round(values.get("fiber_g", 0), 2),
        sodium_mg=round(values.get("sodium_mg", 0), 1),
    )


def _words(text: str) -> set[str]:
    cleaned = "".join(ch if ch.isalnum() else " " for ch in text.lower())
    return {word for word in cleaned.split() if len(word) > 2}
