import unittest

from calorie_tracker_bot.domain import NutritionSource
from calorie_tracker_bot.meal_calc import (
    SOURCE_AI,
    SOURCE_OFF,
    SOURCE_USDA,
    Candidate,
    build_analysis,
    choose,
    is_plausible,
    items_from_saved_analysis,
    overall_source,
    scale,
)
from tests.helpers import item, meal, per100


class ScaleTests(unittest.TestCase):
    def test_grams_times_per_100g(self):
        values = scale(per100(130, 2.7, 28, 0.3, fiber_g=0.4, sodium_mg=1), 250)
        self.assertAlmostEqual(values["calories"], 325)
        self.assertAlmostEqual(values["protein_g"], 6.75)
        self.assertAlmostEqual(values["carbs_g"], 70)
        self.assertAlmostEqual(values["fiber_g"], 1.0)

    def test_zero_or_negative_grams_is_zero(self):
        self.assertEqual(scale(per100(500), 0)["calories"], 0)
        self.assertEqual(scale(per100(500), -50)["calories"], 0)


class PlausibilityTests(unittest.TestCase):
    def test_close_values_accepted(self):
        self.assertTrue(is_plausible(per100(165), per100(150)))

    def test_raw_rice_for_cooked_rice_rejected(self):
        # USDA "rice, raw" (365) vs the AI's cooked-rice guess (130): a wrong match.
        self.assertFalse(is_plausible(per100(365), per100(130)))

    def test_low_calorie_foods_not_judged_by_ratio(self):
        self.assertTrue(is_plausible(per100(15), per100(35)))  # cucumber vs salad guess

    def test_zero_database_value_for_real_food_rejected(self):
        self.assertFalse(is_plausible(per100(0), per100(250)))


class ChooseTests(unittest.TestCase):
    def test_first_plausible_database_entry_wins(self):
        result = choose(item(), [Candidate(SOURCE_USDA, "Rice, white, cooked", per100(130, 2.4, 28.6, 0.2), "168878")])
        self.assertEqual(result.source, SOURCE_USDA)
        self.assertEqual(result.per_100g.calories, 130)

    def test_implausible_entry_falls_back_to_ai_guess(self):
        result = choose(item(), [Candidate(SOURCE_USDA, "Rice, white, raw", per100(365))])
        self.assertEqual(result.source, SOURCE_AI)
        self.assertEqual(result.per_100g.calories, 130)
        self.assertEqual(result.rejected_label, "Rice, white, raw")

    def test_skips_bad_candidate_and_uses_next(self):
        result = choose(
            item(),
            [Candidate(SOURCE_OFF, "Rice crackers", per100(390)), Candidate(SOURCE_USDA, "Rice, cooked", per100(129))],
        )
        self.assertEqual(result.source, SOURCE_USDA)

    def test_barcode_match_trusted_even_if_ai_guess_differs(self):
        result = choose(
            item(fallback=per100(100)),
            [Candidate(SOURCE_OFF, "Protein bar", per100(380), "7290000000001", exact=True)],
        )
        self.assertEqual(result.source, SOURCE_OFF)
        self.assertEqual(result.per_100g.calories, 380)

    def test_no_candidates_uses_ai_guess(self):
        self.assertEqual(choose(item(), [None, None]).source, SOURCE_AI)


class BuildAnalysisTests(unittest.TestCase):
    def test_totals_are_sum_of_items_computed_in_code(self):
        rice = choose(item(grams=200), [Candidate(SOURCE_USDA, "Rice", per100(130, 2.7, 28, 0.3))])
        chicken = choose(
            item(name="חזה עוף", term="chicken breast, grilled", grams=150, fallback=per100(165, 31, 0, 3.6)),
            [Candidate(SOURCE_USDA, "Chicken breast", per100(165, 31, 0, 3.6))],
        )
        analysis = build_analysis(meal(rice.item, chicken.item, name="עוף ואורז"), [rice, chicken])
        # 200g * 130/100 + 150g * 165/100 = 260 + 247.5
        self.assertEqual(analysis.calories, round(260 + 247.5))
        self.assertAlmostEqual(analysis.protein_g, round(5.4 + 46.5, 1))
        self.assertEqual(analysis.serving_size_g, 350)
        self.assertEqual(analysis.nutrition_source, NutritionSource.USDA)
        self.assertEqual([i.calories_estimate for i in analysis.items], [260, 248])
        self.assertEqual(analysis.name, "עוף ואורז")

    def test_ai_fallback_lowers_confidence_and_is_reported(self):
        db = choose(item(conf=0.9), [Candidate(SOURCE_USDA, "Rice", per100(130))])
        ai = choose(item(conf=0.9), [])
        self.assertGreater(build_analysis(meal(db.item), [db]).confidence, build_analysis(meal(ai.item), [ai]).confidence)
        analysis = build_analysis(meal(ai.item), [ai])
        self.assertEqual(analysis.nutrition_source, NutritionSource.AI_ESTIMATE)
        self.assertIn("אורז", analysis.source_metadata.fallback_reason)

    def test_empty_meal_is_zero(self):
        analysis = build_analysis(meal(), [])
        self.assertEqual(analysis.calories, 0)
        self.assertEqual(analysis.confidence, 0)

    def test_overall_source(self):
        self.assertEqual(overall_source([SOURCE_USDA, SOURCE_OFF]), NutritionSource.MIXED)
        self.assertEqual(overall_source([SOURCE_OFF]), NutritionSource.OPEN_FOOD_FACTS)
        self.assertEqual(overall_source([]), NutritionSource.AI_ESTIMATE)


class SavedMealRoundTripTests(unittest.TestCase):
    def test_editing_a_saved_meal_keeps_its_numbers(self):
        rice = choose(item(grams=200), [Candidate(SOURCE_USDA, "Rice", per100(130, 2.7, 28, 0.3))])
        saved = build_analysis(meal(rice.item), [rice])
        rebuilt = items_from_saved_analysis(saved)
        again = build_analysis(rebuilt, [choose(i, []) for i in rebuilt.items])
        self.assertEqual(again.calories, saved.calories)
        self.assertAlmostEqual(again.carbs_g, saved.carbs_g, places=0)

    def test_legacy_meal_without_items(self):
        from calorie_tracker_bot.domain import FoodAnalysis

        legacy = FoodAnalysis(
            name="שקשוקה", calories=420, protein_g=20, carbs_g=15, fat_g=30, sugar_g=8, fiber_g=3,
            sodium_mg=900, confidence=0.7, nutrition_source="ai_estimate", serving_size_g=300,
        )
        rebuilt = items_from_saved_analysis(legacy)
        again = build_analysis(rebuilt, [choose(i, []) for i in rebuilt.items])
        self.assertEqual(again.calories, 420)
        self.assertAlmostEqual(again.sodium_mg, 900)


if __name__ == "__main__":
    unittest.main()
