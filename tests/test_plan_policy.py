import unittest

from calorie_tracker_bot.plan_policy import evaluate_plan_change_request


class PlanPolicyTests(unittest.TestCase):
    def test_rejects_unsafe_plan_change(self):
        decision = evaluate_plan_change_request("make it 100 calories per day")
        self.assertFalse(decision.allowed)
        self.assertIn("not safe", decision.reason)

    def test_allows_reasonable_plan_change(self):
        decision = evaluate_plan_change_request("swap tuna for chicken and add more rice")
        self.assertTrue(decision.allowed)


if __name__ == "__main__":
    unittest.main()
