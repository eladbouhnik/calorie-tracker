import unittest

from calorie_tracker_bot.domain import Language
from calorie_tracker_bot.onboarding import (
    OnboardingDraft,
    OnboardingStep,
    apply_answer,
    first_step,
)


class OnboardingTests(unittest.TestCase):
    def test_onboarding_collects_profile_lose_fat(self):
        draft = OnboardingDraft(telegram_id="123")
        step = first_step()
        self.assertEqual(step, OnboardingStep.NAME)
        self.assertEqual(draft.language, Language.HEBREW)

        step = apply_answer(draft, step, "Daniel")
        self.assertEqual(step, OnboardingStep.SEX)

        step = apply_answer(draft, step, "1")
        self.assertEqual(step, OnboardingStep.AGE)
        self.assertEqual(draft.sex, "male")

        step = apply_answer(draft, step, "28")
        self.assertEqual(step, OnboardingStep.HEIGHT)
        self.assertEqual(draft.age, 28)

        step = apply_answer(draft, step, "180")
        self.assertEqual(step, OnboardingStep.WEIGHT)
        self.assertEqual(draft.height_cm, 180)

        step = apply_answer(draft, step, "82.5")
        self.assertEqual(step, OnboardingStep.GOAL_TYPE)
        self.assertEqual(draft.weight_kg, 82.5)

        step = apply_answer(draft, step, "1")
        self.assertEqual(step, OnboardingStep.GOAL_RATE)
        self.assertEqual(draft.goal_type, "lose_fat")

        step = apply_answer(draft, step, "2")
        self.assertEqual(step, OnboardingStep.TRAININGS)
        self.assertAlmostEqual(draft.goal_rate_kg_per_week, 0.5)

        step = apply_answer(draft, step, "4")
        self.assertEqual(step, OnboardingStep.ABS_REMINDER)

        step = apply_answer(draft, step, "כן")
        self.assertEqual(step, OnboardingStep.PREFERENCES)

        step = apply_answer(draft, step, "כשר, ללא בוטנים")
        self.assertEqual(step, OnboardingStep.COMPLETE)

        profile = draft.to_profile()
        self.assertEqual(profile.name, "Daniel")
        self.assertEqual(profile.age, 28)
        self.assertEqual(profile.sex.value, "male")
        self.assertEqual(profile.height_cm, 180)
        self.assertEqual(profile.weight_kg, 82.5)
        self.assertEqual(profile.goal_type.value, "lose_fat")
        self.assertAlmostEqual(profile.goal_rate_kg_per_week, 0.5)
        self.assertTrue(profile.abs_reminder_enabled)
        self.assertEqual(profile.preferences, ["כשר", "ללא בוטנים"])

    def test_onboarding_maintain_skips_goal_rate(self):
        draft = OnboardingDraft(telegram_id="456")
        step = first_step()
        answers = ["Dana", "2", "30", "165", "60", "3", "3", "לא", "אין"]
        for ans in answers:
            step = apply_answer(draft, step, ans)
        self.assertEqual(step, OnboardingStep.COMPLETE)
        self.assertEqual(draft.goal_type, "maintain")
        self.assertAlmostEqual(draft.goal_rate_kg_per_week, 0.0)

    def test_invalid_height_repeats_step(self):
        draft = OnboardingDraft(telegram_id="123")
        with self.assertRaises(ValueError):
            apply_answer(draft, OnboardingStep.HEIGHT, "40")

    def test_invalid_sex_raises(self):
        draft = OnboardingDraft(telegram_id="123")
        with self.assertRaises(ValueError):
            apply_answer(draft, OnboardingStep.SEX, "robot")

    def test_invalid_goal_type_raises(self):
        draft = OnboardingDraft(telegram_id="123")
        with self.assertRaises(ValueError):
            apply_answer(draft, OnboardingStep.GOAL_TYPE, "get jacked")

    def test_goal_rate_numeric_input(self):
        draft = OnboardingDraft(telegram_id="123")
        draft.goal_type = "lose_fat"
        apply_answer(draft, OnboardingStep.GOAL_RATE, "0.75")
        self.assertAlmostEqual(draft.goal_rate_kg_per_week, 0.75)

    def test_sex_accepts_numeric(self):
        draft = OnboardingDraft(telegram_id="123")
        apply_answer(draft, OnboardingStep.SEX, "1")
        self.assertEqual(draft.sex, "male")
        draft2 = OnboardingDraft(telegram_id="456")
        apply_answer(draft2, OnboardingStep.SEX, "2")
        self.assertEqual(draft2.sex, "female")

    def test_language_defaults_hebrew(self):
        draft = OnboardingDraft(telegram_id="123")
        self.assertEqual(draft.language, Language.HEBREW)


if __name__ == "__main__":
    unittest.main()
