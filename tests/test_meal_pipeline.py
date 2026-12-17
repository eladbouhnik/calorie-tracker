import asyncio
import unittest

from calorie_tracker_bot.domain import NutritionSource, OpenFoodFactsMatch
from calorie_tracker_bot.meal_pipeline import NutritionResolver
from calorie_tracker_bot.usda import UsdaMatch
from tests.helpers import item, meal, per100


class FakeUsda:
    def __init__(self, table):
        self.table = table
        self.queries = []

    async def best_match(self, query):
        self.queries.append(query)
        per = self.table.get(query)
        return UsdaMatch(fdc_id=1, description=query.title(), data_type="SR Legacy", per_100g=per) if per else None


class FakeOff:
    def __init__(self, products=None, search=None, fail=False):
        self.products = products or {}
        self.search = search or {}
        self.fail = fail
        self.barcodes = []

    async def get_product(self, code):
        self.barcodes.append(code)
        return self.products.get(code)

    async def search_best_match(self, query):
        if self.fail:
            raise RuntimeError("network")
        return self.search.get(query)


def off_match(name, cal, code="", conf=0.9):
    return OpenFoodFactsMatch(query=name, product_name=name, code=code, confidence=conf,
                              nutrition_per_100g={"calories": cal, "protein_g": 10, "carbs_g": 10, "fat_g": 5})


class PipelineTests(unittest.TestCase):
    def test_generic_food_uses_usda_and_code_math(self):
        usda = FakeUsda({"rice, white, cooked": per100(130, 2.7, 28, 0.3)})
        analysis = asyncio.run(NutritionResolver(usda, FakeOff()).analyze(meal(item(grams=300))))
        self.assertEqual(analysis.calories, 390)
        self.assertEqual(analysis.nutrition_source, NutritionSource.USDA)

    def test_barcode_from_photo_wins_for_packaged_item(self):
        bar = item(name="חטיף", term="protein bar", grams=60, packaged=True, fallback=per100(350))
        off = FakeOff(products={"4006381333931": off_match("Bar X", 400, "4006381333931")})
        analysis = asyncio.run(
            NutritionResolver(FakeUsda({}), off).analyze(meal(bar, barcode="4006381333931"))
        )
        self.assertEqual(analysis.calories, 240)
        self.assertEqual(analysis.nutrition_source, NutritionSource.OPEN_FOOD_FACTS)

    def test_invalid_barcode_not_looked_up(self):
        off = FakeOff()
        asyncio.run(NutritionResolver(FakeUsda({}), off).analyze(meal(item(), barcode="4006381333932")))
        self.assertEqual(off.barcodes, [])

    def test_decoded_barcode_preferred_over_ai_digits(self):
        off = FakeOff()
        asyncio.run(NutritionResolver(FakeUsda({}), off).analyze(
            meal(item(), barcode="4006381333931"), decoded_barcode="036000291452"))
        self.assertEqual(off.barcodes, ["036000291452"])

    def test_lookup_failure_falls_back_to_ai_estimate(self):
        packaged = item(term="yogurt", packaged=True, brand="Tara", fallback=per100(60))
        analysis = asyncio.run(NutritionResolver(FakeUsda({}), FakeOff(fail=True)).analyze(meal(packaged)))
        self.assertEqual(analysis.nutrition_source, NutritionSource.AI_ESTIMATE)
        self.assertEqual(analysis.calories, 120)

    def test_low_confidence_off_search_ignored(self):
        packaged = item(term="cheese", packaged=True, brand="X", grams=100, fallback=per100(300))
        off = FakeOff(search={"X cheese": off_match("Cheese", 280, conf=0.4)})
        analysis = asyncio.run(NutritionResolver(FakeUsda({"cheese": per100(310)}), off).analyze(meal(packaged)))
        self.assertEqual(analysis.calories, 310)  # USDA, not the weak OFF hit

    def test_items_without_search_term_keep_their_numbers(self):
        saved = item(term="", grams=100, fallback=per100(250))
        usda = FakeUsda({})
        analysis = asyncio.run(NutritionResolver(usda, FakeOff()).analyze(meal(saved)))
        self.assertEqual(analysis.calories, 250)


if __name__ == "__main__":
    unittest.main()
