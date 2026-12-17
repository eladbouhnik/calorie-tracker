import unittest

from calorie_tracker_bot.barcode import is_valid_gtin, normalize, pick_barcode
from calorie_tracker_bot.domain import OpenFoodFactsMatch
from calorie_tracker_bot.nutrition import extract_nutrition_per_100g
from calorie_tracker_bot.open_food_facts import match_per_100g
from calorie_tracker_bot.usda import parse_nutrients, pick_best

# Shape of FoodData Central /foods/search results (Foundation / SR Legacy).
RICE_COOKED = {
    "fdcId": 168878,
    "description": "Rice, white, long-grain, regular, enriched, cooked",
    "dataType": "SR Legacy",
    "foodNutrients": [
        {"nutrientId": 1003, "nutrientNumber": "203", "unitName": "G", "value": 2.69},
        {"nutrientId": 1004, "nutrientNumber": "204", "unitName": "G", "value": 0.28},
        {"nutrientId": 1005, "nutrientNumber": "205", "unitName": "G", "value": 28.2},
        {"nutrientId": 1008, "nutrientNumber": "208", "unitName": "KCAL", "value": 130},
        {"nutrientId": 1062, "nutrientNumber": "268", "unitName": "KJ", "value": 544},
        {"nutrientId": 1093, "nutrientNumber": "307", "unitName": "MG", "value": 1},
        {"nutrientId": 1079, "nutrientNumber": "291", "unitName": "G", "value": 0.4},
    ],
}
RICE_FLOUR = {
    "fdcId": 1,
    "description": "Rice flour, white",
    "dataType": "SR Legacy",
    "foodNutrients": [{"nutrientNumber": "208", "unitName": "KCAL", "value": 366}],
}
FOUNDATION_ATWATER_ONLY = {
    "fdcId": 2,
    "description": "Chicken, breast, meat only, cooked, roasted",
    "dataType": "Foundation",
    "foodNutrients": [
        {"nutrientId": 2047, "nutrientNumber": "957", "unitName": "KCAL", "value": 159},
        {"nutrientId": 1003, "nutrientNumber": "203", "unitName": "G", "value": 32.1},
    ],
}


class UsdaTests(unittest.TestCase):
    def test_parses_per_100g_values(self):
        values = parse_nutrients(RICE_COOKED["foodNutrients"])
        self.assertEqual(values.calories, 130)  # KCAL, not the KJ entry
        self.assertEqual(values.protein_g, 2.69)
        self.assertEqual(values.sodium_mg, 1)
        self.assertEqual(values.fiber_g, 0.4)

    def test_foundation_atwater_energy(self):
        self.assertEqual(parse_nutrients(FOUNDATION_ATWATER_ONLY["foodNutrients"]).calories, 159)

    def test_energy_computed_from_macros_when_missing(self):
        values = parse_nutrients([
            {"nutrientNumber": "203", "unitName": "G", "value": 10},
            {"nutrientNumber": "205", "unitName": "G", "value": 20},
            {"nutrientNumber": "204", "unitName": "G", "value": 5},
        ])
        self.assertEqual(values.calories, 165)

    def test_no_nutrients_is_none(self):
        self.assertIsNone(parse_nutrients([]))

    def test_pick_best_prefers_word_overlap(self):
        best = pick_best([RICE_FLOUR, RICE_COOKED], "rice, white, cooked")
        self.assertEqual(best.fdc_id, 168878)

    def test_pick_best_empty(self):
        self.assertIsNone(pick_best([], "anything"))


class OpenFoodFactsTests(unittest.TestCase):
    def test_per_serving_energy_is_not_used_as_per_100g(self):
        # Regression: energy-kcal_serving used to be read as a per-100g value.
        extracted = extract_nutrition_per_100g({"energy-kcal_serving": 90, "proteins_100g": 5})
        self.assertNotEqual(extracted.get("calories"), 90)

    def test_kj_only_converted(self):
        self.assertAlmostEqual(extract_nutrition_per_100g({"energy_100g": 418.4})["calories"], 100)

    def test_match_to_per_100g(self):
        match = OpenFoodFactsMatch(
            query="q", product_name="Yogurt", confidence=0.9,
            nutrition_per_100g={"calories": 60, "protein_g": 10, "carbs_g": 4, "fat_g": 0},
        )
        self.assertEqual(match_per_100g(match).calories, 60)


class BarcodeTests(unittest.TestCase):
    def test_valid_codes(self):
        self.assertTrue(is_valid_gtin("4006381333931"))  # EAN-13
        self.assertTrue(is_valid_gtin("036000291452"))  # UPC-A
        self.assertTrue(is_valid_gtin("96385074"))  # EAN-8

    def test_misread_digit_rejected(self):
        self.assertFalse(is_valid_gtin("4006381333932"))
        self.assertFalse(is_valid_gtin("12345"))
        self.assertFalse(is_valid_gtin(""))

    def test_normalize_and_pick(self):
        self.assertEqual(normalize("4 006381 333931"), "4006381333931")
        self.assertEqual(pick_barcode(None, "4 006381 333931"), "4006381333931")
        self.assertEqual(pick_barcode("036000291452", "4006381333931"), "036000291452")
        self.assertIsNone(pick_barcode(None, "4006381333932"))


if __name__ == "__main__":
    unittest.main()
