"""Free text like "what did I eat today" must reach the real command, not free chat."""
import asyncio
import typing
import unittest

from calorie_tracker_bot.domain import FREE_TEXT_INTENTS, FreeTextIntent
from calorie_tracker_bot.handlers.text import handle_text
from tests.test_meal_flow import Ctx, Msg, Repo, Update, build

TODAY_MEALS = [{"name": "שקשוקה", "date": "2026-12-17T08:00:00+00:00", "meal_type": "breakfast",
                "food_values": [{"calories": 450, "protein_g": 25, "carbs_g": 20, "fat_g": 30}]}]


class IntentRepo(Repo):
    def __init__(self):
        super().__init__()
        self.weights = []

    async def daily_macro_totals(self, user_id, start, end):
        return {"meals": 1, "calories": 450, "protein_g": 25, "carbs_g": 20, "fat_g": 30}

    async def day_overview(self, user_id, start, end):
        return await self.daily_macro_totals(user_id, start, end), TODAY_MEALS

    async def weekly_summary(self, user_id, tz):
        return [{"date": "2026-12-17", "meals": 1, "calories": 450, "protein_g": 25, "carbs_g": 20, "fat_g": 30}]

    async def latest_meat_meal_at(self, user_id):
        return None

    async def log_weight(self, user_id, kg):
        self.weights.append(kg)

    async def recent_weights(self, user_id, limit=30):
        return [{"weight_kg": w, "logged_at": "2026-12-17T06:00:00+00:00"} for w in self.weights]


class IntentAi:
    def __init__(self, intent, reply="", weight=None):
        self.result = FreeTextIntent(intent=intent, reply=reply, weight_kg=weight)

    async def classify_and_respond(self, text, profile, plan, totals, history):
        return self.result


def say(text, intent, reply="", weight=None):
    services = build(repo=IntentRepo())
    services.ai = IntentAi(intent, reply, weight)
    msg = Msg(text=text)
    asyncio.run(handle_text(Update(msg), Ctx(services)))
    return services, msg.replies


class FreeTextIntentTests(unittest.TestCase):
    def test_what_did_i_eat_today_sends_today_summary(self):
        _, replies = say("מה אכלתי היום?", "show_today", reply="ignored")
        self.assertEqual(len(replies), 1)
        self.assertIn("450 / 2,000", replies[0])
        self.assertIn("שקשוקה", replies[0])

    def test_week_routes_to_week_summary(self):
        _, replies = say("איך היה השבוע?", "show_week")
        self.assertNotIn("ignored", replies[0])
        self.assertEqual(len(replies), 1)

    def test_weight_with_number_is_saved(self):
        services, replies = say("אני שוקל היום 73.5", "log_weight", weight=73.5)
        self.assertEqual(services.repo.weights, [73.5])
        self.assertIn("73.5", replies[0])

    def test_weight_out_of_range_asks_instead_of_saving(self):
        services, replies = say("שוקל 7", "log_weight", weight=7)
        self.assertEqual(services.repo.weights, [])
        self.assertIn(5, services.state.pending_weight_entry)

    def test_weight_without_number_prompts(self):
        services, _ = say("אני רוצה לרשום משקל", "weight_prompt")
        self.assertIn(5, services.state.pending_weight_entry)

    def test_halavi_question_routes_to_halavi(self):
        _, replies = say("אפשר כבר לאכול חלבי?", "halavi")
        self.assertEqual(len(replies), 1)

    def test_real_question_still_gets_chat_reply(self):
        services, replies = say("כמה חלבון יש בביצה?", "chat", reply="כ-6 גרם חלבון בביצה גדולה.")
        self.assertEqual(replies, ["כ-6 גרם חלבון בביצה גדולה."])
        self.assertEqual(len(services.state.chat_histories[5]), 2)

    def test_intent_list_matches_schema(self):
        literal = typing.get_args(FreeTextIntent.model_fields["intent"].annotation)
        self.assertEqual(set(literal), set(FREE_TEXT_INTENTS))


if __name__ == "__main__":
    unittest.main()
