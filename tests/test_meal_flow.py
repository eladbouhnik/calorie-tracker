"""End-to-end through the real handlers with fake Telegram / OpenAI / Supabase."""
import asyncio
import unittest

from calorie_tracker_bot.config import Settings
from calorie_tracker_bot.domain import DietPlan
from calorie_tracker_bot.handlers.callbacks import handle_callback
from calorie_tracker_bot.handlers.meals import handle_photo
from calorie_tracker_bot.handlers.text import handle_text
from calorie_tracker_bot.meal_pipeline import NutritionResolver
from calorie_tracker_bot.repository import SupabaseRepository
from calorie_tracker_bot.runtime_state import RuntimeState
from calorie_tracker_bot.services import Services
from calorie_tracker_bot.state_store import StateStore
from tests.helpers import item, meal, per100
from tests.test_meal_pipeline import FakeOff, FakeUsda
from tests.test_state_and_health import MemoryRepo

PLAN_ROW = {"daily_calories": 2000, "protein_g": 150, "carbs_g": 200, "fat_g": 60, "plan_text": "balanced plan text"}
USER = {"id": "u1", "telegram_id": "5", "name": "Dana", "language": "he", "height_cm": 170, "weight_kg": 70,
        "num_of_trainings": 3, "abs_workout": True, "goal_type": "maintain", "plan_id": "p1"}


class Repo(MemoryRepo):
    def __init__(self):
        super().__init__()
        self.inserted = []
        self.updated = []

    async def get_user_by_telegram_id(self, telegram_id):
        return USER

    async def get_active_plan(self, user_id):
        return PLAN_ROW

    def user_profile_from_row(self, row):
        return SupabaseRepository.user_profile_from_row(None, row)

    def plan_from_row(self, row):
        return DietPlan(**row)

    async def insert_food_analysis(self, user_id, analysis, file_id):
        self.inserted.append((user_id, analysis, file_id))

    async def update_food(self, food_id, analysis):
        self.updated.append((food_id, analysis))


class Ai:
    def __init__(self):
        self.vision_calls = []
        self.corrections = []

    async def identify_meal(self, images, profile):
        self.vision_calls.append(len(images))
        return meal(item(grams=200 * len(images)))

    async def correct_meal(self, current, correction, profile):
        self.corrections.append(correction)
        return current.model_copy(update={"items": [i.model_copy(update={"grams": 100}) for i in current.items]})


class Msg:
    def __init__(self, photo_id=None, text=None):
        self.replies = []
        self.photo = [type("P", (), {"file_id": photo_id})()] if photo_id else []
        self.document = None
        self.text = text

    async def reply_text(self, text, **kwargs):
        self.replies.append(text)


class Query:
    def __init__(self, data, msg):
        self.data = data
        self.message = msg

    async def answer(self):
        pass

    async def edit_message_reply_markup(self, reply_markup=None):
        pass


class Update:
    def __init__(self, msg=None, query=None):
        self.effective_user = type("U", (), {"id": 5})()
        self.effective_message = msg
        self.callback_query = query


class Bot:
    async def get_file(self, file_id):
        class F:
            async def download_as_bytearray(self):
                return bytearray(b"jpeg-bytes")

        return F()


class Ctx:
    def __init__(self, services):
        self.application = type("A", (), {"bot_data": {"services": services}})()
        self.bot = Bot()
        self.args = []


def build(repo=None, state=None):
    settings = Settings(
        telegram_bot_token="t", openai_api_key="k", openai_vision_model="v", openai_chat_model="c",
        openai_plan_model="p", supabase_url="u", supabase_service_role_key="k", app_timezone="Asia/Jerusalem",
        open_food_facts_user_agent="ua", log_level="INFO",
    )
    repo = repo or Repo()
    state = state or RuntimeState()
    usda = FakeUsda({"rice, white, cooked": per100(130, 2.7, 28, 0.3)})
    return Services(settings=settings, repo=repo, ai=Ai(), food_data=None, reminders=None, state=state,
                    store=StateStore(repo, state), resolver=NutritionResolver(usda, FakeOff()))


class MealFlowTests(unittest.TestCase):
    def test_photo_then_save(self):
        services = build()
        ctx = Ctx(services)
        asyncio.run(handle_photo(Update(Msg(photo_id="file-1")), ctx))
        self.assertEqual(services.ai.vision_calls, [1])  # exactly one AI call per photo
        self.assertEqual(services.state.pending_meals[5].analysis.calories, 260)
        self.assertIn((("5", "pending_meal")), services.repo.rows)

        msg = Msg()
        asyncio.run(handle_callback(Update(msg, Query("meal_accept", msg)), ctx))
        user_id, analysis, file_id = services.repo.inserted[0]
        self.assertEqual((user_id, analysis.calories, file_id), ("u1", 260, "file-1"))
        self.assertIsNotNone(analysis.consumed_at)
        self.assertNotIn(5, services.state.pending_meals)
        self.assertEqual(services.repo.rows, {})  # persisted pending row cleared

    def test_add_photo_reanalyses_both_in_one_call(self):
        services = build()
        ctx = Ctx(services)
        asyncio.run(handle_photo(Update(Msg(photo_id="f1")), ctx))
        msg = Msg()
        asyncio.run(handle_callback(Update(msg, Query("photo_add_more", msg)), ctx))
        asyncio.run(handle_photo(Update(Msg(photo_id="f2")), ctx))
        self.assertEqual(services.ai.vision_calls, [1, 2])
        self.assertEqual(services.state.pending_meals[5].telegram_file_ids, ["f1", "f2"])
        self.assertEqual(services.state.pending_meals[5].analysis.calories, 520)

    def test_correction_recomputes_in_code(self):
        services = build()
        ctx = Ctx(services)
        asyncio.run(handle_photo(Update(Msg(photo_id="f1")), ctx))
        asyncio.run(handle_text(Update(Msg(text="רק 100 גרם")), ctx))
        self.assertEqual(services.ai.corrections, ["רק 100 גרם"])
        self.assertEqual(services.state.pending_meals[5].analysis.calories, 130)

    def test_confirmation_survives_restart(self):
        repo = Repo()
        services = build(repo=repo)
        asyncio.run(handle_photo(Update(Msg(photo_id="f1")), Ctx(services)))

        # "restart": new memory, same table
        state = RuntimeState()
        asyncio.run(StateStore(repo, state).load())
        restarted = build(repo=repo, state=state)
        msg = Msg()
        asyncio.run(handle_callback(Update(msg, Query("meal_accept", msg)), Ctx(restarted)))
        self.assertEqual(repo.inserted[0][1].calories, 260)


if __name__ == "__main__":
    unittest.main()
