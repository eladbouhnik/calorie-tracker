from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from .domain import OpenFoodFactsMatch, Per100g
from .nutrition import extract_nutrition_per_100g

logger = logging.getLogger(__name__)

_CACHE_MISS = object()


class OpenFoodFactsClient:
    def __init__(
        self,
        user_agent: str,
        base_url: str = "https://world.openfoodfacts.org",
        timeout_seconds: float = 12,
        cache_ttl_seconds: float = 6 * 3600,
        cache_max_size: int = 256,
    ) -> None:
        self.user_agent = user_agent
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self._cache: dict[str, tuple[OpenFoodFactsMatch | None, float]] = {}
        self._cache_ttl = cache_ttl_seconds
        self._cache_max = cache_max_size
        self._client: httpx.AsyncClient | None = None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=self.timeout_seconds, headers={"User-Agent": self.user_agent}
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()

    async def get_product(self, barcode: str) -> OpenFoodFactsMatch | None:
        """Exact product lookup by barcode (EAN/UPC)."""
        key = f"barcode:{barcode}"
        cached = self._cache.get(key, _CACHE_MISS)
        if cached is not _CACHE_MISS:
            result, ts = cached  # type: ignore[misc]
            if time.time() - ts < self._cache_ttl:
                return result
        started = time.perf_counter()
        try:
            response = await self._http().get(
                f"{self.base_url}/api/v2/product/{barcode}.json",
                params={"fields": ",".join(_PRODUCT_FIELDS)},
            )
            if response.status_code == 404:
                payload: dict[str, Any] = {}
            else:
                response.raise_for_status()
                payload = response.json()
        except Exception as exc:
            logger.warning("Open Food Facts barcode lookup failed | error=%s", type(exc).__name__)
            return None
        product = payload.get("product") if payload.get("status") in (1, "1", "success_with_warnings", "success") else None
        match = None
        if product and self._has_useful_nutrition(product):
            match = self._product_to_match(query=barcode, product=product, rank=0)
            match = match.model_copy(update={"confidence": 0.95, "code": barcode})
        logger.info(
            "Open Food Facts barcode lookup | found=%s | product=%r | elapsed_ms=%s",
            bool(match),
            match.product_name if match else None,
            int((time.perf_counter() - started) * 1000),
        )
        self._remember(key, match)
        return match

    def _remember(self, key: str, value: OpenFoodFactsMatch | None) -> None:
        if len(self._cache) >= self._cache_max:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = (value, time.time())

    async def search_best_match(self, query: str) -> OpenFoodFactsMatch | None:
        key = query.strip().lower()
        cached = self._cache.get(key, _CACHE_MISS)
        if cached is not _CACHE_MISS:
            result, ts = cached  # type: ignore[misc]
            if time.time() - ts < self._cache_ttl:
                logger.debug("Open Food Facts cache hit | query=%r", key)
                return result

        matches = await self.search(query, page_size=5)
        best = matches[0] if matches else None
        if best:
            logger.info(
                "Open Food Facts best match | query=%r | product=%r | confidence=%.2f",
                query,
                best.product_name,
                best.confidence,
            )
        else:
            logger.info("Open Food Facts no match | query=%r", query)

        self._remember(key, best)
        return best

    async def search(self, query: str, page_size: int = 5) -> list[OpenFoodFactsMatch]:
        if not query.strip():
            logger.info("Open Food Facts search skipped for empty query")
            return []

        started = time.perf_counter()
        logger.info("Open Food Facts search started | query=%r | page_size=%s", query, page_size)
        params = {
            "search_terms": query,
            "search_simple": 1,
            "action": "process",
            "json": 1,
            "page_size": page_size,
            "fields": ",".join(_PRODUCT_FIELDS),
        }
        try:
            response = await self._http().get(f"{self.base_url}/cgi/search.pl", params=params)
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPStatusError as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            logger.warning(
                "Open Food Facts search unavailable; falling back | query=%r | status=%s | elapsed_ms=%s",
                query,
                exc.response.status_code,
                elapsed_ms,
            )
            return []
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            logger.warning(
                "Open Food Facts search failed; falling back | query=%r | error=%s | elapsed_ms=%s",
                query,
                type(exc).__name__,
                elapsed_ms,
            )
            return []

        products = payload.get("products") or []
        matches = [
            self._product_to_match(query=query, product=product, rank=index)
            for index, product in enumerate(products)
            if self._has_useful_nutrition(product)
        ]
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        logger.info(
            "Open Food Facts search completed | query=%r | products=%s | useful_matches=%s | elapsed_ms=%s",
            query,
            len(products),
            len(matches),
            elapsed_ms,
        )
        return matches

    def _product_to_match(
        self,
        query: str,
        product: dict[str, Any],
        rank: int,
    ) -> OpenFoodFactsMatch:
        name = (
            product.get("product_name")
            or product.get("generic_name")
            or product.get("brands")
            or query
        )
        nutrition = extract_nutrition_per_100g(product.get("nutriments") or {})
        rank_score = max(0.45, 0.9 - (rank * 0.08))
        name_score = _simple_name_score(query, str(name))
        confidence = round((rank_score + name_score) / 2, 2)
        return OpenFoodFactsMatch(
            query=query,
            product_name=str(name),
            code=product.get("code"),
            confidence=confidence,
            nutrition_per_100g=nutrition,
            ingredients_text=product.get("ingredients_text") or "",
            allergens=_clean_tags(product.get("allergens_tags") or []),
            labels=_clean_tags(product.get("labels_tags") or []),
            raw={
                "brands": product.get("brands"),
                "categories_tags": product.get("categories_tags") or [],
            },
        )

    @staticmethod
    def _has_useful_nutrition(product: dict[str, Any]) -> bool:
        nutriments = product.get("nutriments") or {}
        nutrition = extract_nutrition_per_100g(nutriments)
        return "calories" in nutrition or any(
            key in nutrition for key in ("protein_g", "carbs_g", "fat_g")
        )


_PRODUCT_FIELDS = [
    "code",
    "product_name",
    "generic_name",
    "brands",
    "nutriments",
    "ingredients_text",
    "allergens_tags",
    "labels_tags",
    "categories_tags",
]


def match_per_100g(match: OpenFoodFactsMatch) -> Per100g | None:
    values = match.nutrition_per_100g
    if "calories" not in values:
        if not any(k in values for k in ("protein_g", "carbs_g", "fat_g")):
            return None
        calories = 4 * values.get("protein_g", 0) + 4 * values.get("carbs_g", 0) + 9 * values.get("fat_g", 0)
    else:
        calories = values["calories"]
    return Per100g(
        calories=max(0.0, calories),
        protein_g=max(0.0, values.get("protein_g", 0)),
        carbs_g=max(0.0, values.get("carbs_g", 0)),
        fat_g=max(0.0, values.get("fat_g", 0)),
        sugar_g=max(0.0, values.get("sugar_g", 0)),
        fiber_g=max(0.0, values.get("fiber_g", 0)),
        sodium_mg=max(0.0, values.get("sodium_mg", 0)),
    )


def _simple_name_score(query: str, name: str) -> float:
    query_terms = {term for term in query.lower().split() if len(term) > 2}
    name_terms = {term for term in name.lower().split() if len(term) > 2}
    if not query_terms or not name_terms:
        return 0.55
    overlap = len(query_terms & name_terms)
    return min(0.95, 0.45 + (overlap / len(query_terms)) * 0.5)


def _clean_tags(tags: list[str]) -> list[str]:
    cleaned: list[str] = []
    for tag in tags:
        if ":" in tag:
            tag = tag.split(":", 1)[1]
        cleaned.append(tag.replace("-", " "))
    return cleaned
