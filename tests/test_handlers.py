import asyncio
import unittest

from calorie_tracker_bot.app import Services, start
from calorie_tracker_bot.runtime_state import RuntimeState


class FakeMessage:
    def __init__(self):
        self.replies = []

    async def reply_text(self, text):
        self.replies.append(text)


class FakeUser:
    id = 123


class FakeUpdate:
    def __init__(self):
        self.effective_user = FakeUser()
        self.effective_message = FakeMessage()


class FakeRepo:
    def get_user_by_telegram_id(self, telegram_id):
        return None


class FakeApplication:
    def __init__(self, services):
        self.bot_data = {"services": services}


class FakeContext:
    def __init__(self, services):
        self.application = FakeApplication(services)


class HandlerTests(unittest.TestCase):
    def test_start_begins_onboarding_for_new_user(self):
        services = Services(
            settings=None,
            repo=FakeRepo(),
            ai=None,
            food_data=None,
            reminders=None,
            state=RuntimeState(),
        )
        update = FakeUpdate()
        context = FakeContext(services)

        asyncio.run(start(update, context))

        self.assertIn(123, services.state.onboarding_drafts)
        self.assertIn("language", update.effective_message.replies[0].lower())


if __name__ == "__main__":
    unittest.main()
