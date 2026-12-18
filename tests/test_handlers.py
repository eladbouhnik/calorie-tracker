import asyncio
import unittest

from calorie_tracker_bot.config import Settings
from calorie_tracker_bot.handlers.onboarding_flow import handle_password, start
from calorie_tracker_bot.runtime_state import RuntimeState
from calorie_tracker_bot.services import Services


class FakeMessage:
    def __init__(self):
        self.replies = []

    async def reply_text(self, text, **kwargs):
        self.replies.append(text)


class FakeUser:
    id = 123


class FakeUpdate:
    def __init__(self):
        self.effective_user = FakeUser()
        self.effective_message = FakeMessage()


class FakeRepo:
    async def get_user_by_telegram_id(self, telegram_id):
        return None


class FakeStore:
    def __init__(self):
        self.calls = []

    async def onboarding(self, telegram_id):
        self.calls.append(("onboarding", telegram_id))


class FakeApplication:
    def __init__(self, services):
        self.bot_data = {"services": services}


class FakeContext:
    def __init__(self, services):
        self.application = FakeApplication(services)


def make_services(password):
    settings = Settings(
        telegram_bot_token="t", openai_api_key="k", openai_vision_model="v", openai_chat_model="c",
        openai_plan_model="p", supabase_url="u", supabase_service_role_key="k", app_timezone="Asia/Jerusalem",
        open_food_facts_user_agent="ua", log_level="INFO", bot_password=password,
    )
    return Services(settings=settings, repo=FakeRepo(), ai=None, food_data=None, reminders=None,
                    state=RuntimeState(), store=FakeStore())


class StartAndPasswordTests(unittest.TestCase):
    def test_new_user_gets_password_gate_and_it_is_persisted(self):
        services = make_services("s3cret")
        update = FakeUpdate()
        asyncio.run(start(update, FakeContext(services)))
        self.assertIn(123, services.state.pending_password)
        self.assertIn(("onboarding", 123), services.store.calls)

    def test_registration_closed_without_password_configured(self):
        services = make_services("")
        update = FakeUpdate()
        asyncio.run(start(update, FakeContext(services)))
        self.assertNotIn(123, services.state.pending_password)
        self.assertIn("סגורה", update.effective_message.replies[0])

    def test_correct_password_starts_onboarding(self):
        services = make_services("s3cret")
        services.state.pending_password.add(123)
        asyncio.run(handle_password(FakeUpdate(), services, 123, " s3cret "))
        self.assertNotIn(123, services.state.pending_password)
        self.assertIn(123, services.state.onboarding_drafts)

    def test_wrong_password_rejected(self):
        services = make_services("s3cret")
        services.state.pending_password.add(123)
        update = FakeUpdate()
        asyncio.run(handle_password(update, services, 123, "guess"))
        self.assertIn(123, services.state.pending_password)
        self.assertNotIn(123, services.state.onboarding_drafts)


if __name__ == "__main__":
    unittest.main()
