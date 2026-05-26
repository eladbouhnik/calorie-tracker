import unittest

from calorie_tracker_bot.nutrition import extract_nutrition_per_100g, scale_per_100g


class NutritionTests(unittest.TestCase):
    def test_extracts_open_food_facts_nutrients(self):
        nutriments = {
            "energy-kcal_100g": 250,
            "proteins_100g": 10,
            "carbohydrates_100g": 30,
            "fat_100g": 8,
            "sugars_100g": 4,
            "fiber_100g": 3,
            "sodium_100g": 0.4,
        }
        extracted = extract_nutrition_per_100g(nutriments)
        self.assertEqual(extracted["calories"], 250)
        self.assertEqual(extracted["protein_g"], 10)
        self.assertEqual(extracted["sodium_mg"], 400)

    def test_scales_per_100g_to_portion(self):
        totals = scale_per_100g(
            {
                "calories": 250,
                "protein_g": 10,
                "carbs_g": 30,
                "fat_g": 8,
                "sugar_g": 4,
                "fiber_g": 3,
                "sodium_mg": 400,
            },
            grams=150,
        )
        self.assertEqual(totals.calories, 375)
        self.assertEqual(totals.protein_g, 15)
        self.assertEqual(totals.sodium_mg, 600)


if __name__ == "__main__":
    unittest.main()
