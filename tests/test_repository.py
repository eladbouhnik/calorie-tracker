import unittest

from calorie_tracker_bot.domain import DietPlan
from calorie_tracker_bot.repository import SupabaseRepository


class FakeResult:
    def __init__(self, data):
        self.data = data


class FakeTable:
    def __init__(self, client, name):
        self.client = client
        self.name = name
        self.action = None
        self.payload = None

    def update(self, payload):
        self.action = "update"
        self.payload = payload
        self.client.operations.append((self.name, self.action, payload))
        return self

    def insert(self, payload):
        self.action = "insert"
        self.payload = payload
        self.client.operations.append((self.name, self.action, payload))
        return self

    def eq(self, *args):
        self.client.operations.append((self.name, "eq", args))
        return self

    def execute(self):
        if self.name == "plans" and self.action == "insert":
            return FakeResult([{"id": "plan-1", **self.payload}])
        return FakeResult([{"id": "ok"}])


class FakeClient:
    def __init__(self):
        self.operations = []

    def table(self, name):
        return FakeTable(self, name)


class RepositoryTests(unittest.TestCase):
    def test_insert_plan_archives_old_plan_and_updates_user_pointer(self):
        repo = SupabaseRepository.__new__(SupabaseRepository)
        repo.client = FakeClient()
        plan = DietPlan(
            daily_calories=2200,
            protein_g=160,
            carbs_g=220,
            fat_g=70,
            allowed_foods=["chicken"],
            preferred_foods=["rice"],
            restrictions=["no peanuts"],
            plan_text="Eat balanced meals with enough protein.",
        )

        inserted = repo.insert_plan("user-1", plan)

        self.assertEqual(inserted["id"], "plan-1")
        self.assertIn(("plans", "update", {"status": "archived"}), repo.client.operations)
        self.assertIn(("users", "update", {"plan_id": "plan-1"}), repo.client.operations)


if __name__ == "__main__":
    unittest.main()
