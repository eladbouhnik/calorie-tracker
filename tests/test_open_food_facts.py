import unittest

from calorie_tracker_bot.open_food_facts import OpenFoodFactsClient


class OpenFoodFactsMappingTests(unittest.TestCase):
    def test_product_to_match_maps_nutrition(self):
        client = OpenFoodFactsClient(user_agent="test")
        match = client._product_to_match(
            query="protein yogurt",
            rank=0,
            product={
                "code": "123",
                "product_name": "Protein Yogurt",
                "nutriments": {
                    "energy-kcal_100g": 90,
                    "proteins_100g": 12,
                    "carbohydrates_100g": 5,
                    "fat_100g": 1,
                },
                "allergens_tags": ["en:milk"],
                "labels_tags": ["en:high-protein"],
            },
        )
        self.assertEqual(match.product_name, "Protein Yogurt")
        self.assertEqual(match.nutrition_per_100g["calories"], 90)
        self.assertEqual(match.allergens, ["milk"])
        self.assertEqual(match.labels, ["high protein"])


if __name__ == "__main__":
    unittest.main()
