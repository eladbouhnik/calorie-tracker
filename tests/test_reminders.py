import asyncio
import random
import unittest
from datetime import date, datetime
from zoneinfo import ZoneInfo

from calorie_tracker_bot.domain import DietPlan
from calorie_tracker_bot.reminders import (
    ABS_TEXT,
    LOG_NUDGE_TEXT,
    REMINDERS,
    WEIGH_IN_TEXT,
    ReminderService,
    default_settings,
    restore_user_reminders,
    settings_keyboard,
)
from calorie_tracker_bot.runtime_state import RuntimeState

TZ = ZoneInfo("Asia/Jerusalem")
PLAN = DietPlan(daily_calories=2000, protein_g=150, carbs_g=200, fat_g=60, plan_text="balanced plan text")


def run(coro):
    return asyncio.run(coro)


class FakeRepo:
    def __init__(self, weighed=False, meals=None, plan=True, user=True, name="דנה"):
        self.weighed = weighed
        self.meals = meals or []
        self.plan = plan
        self.user = {"id": "u1", "telegram_id": "42", "name": name, "abs_workout": True} if user else None
        self.windows = []
        self.reminder_rows = {}

    async def get_user_by_telegram_id(self, telegram_id):
        return self.user

    async def has_weight_between(self, user_id, start, end):
        self.windows.append((start, end))
        return self.weighed

    async def count_foods_between(self, user_id, start, end):
        return len(self.meals)

    async def get_active_plan(self, user_id):
        return {"plan": True} if self.plan else None

    def plan_from_row(self, row):
        return PLAN

    async def day_overview(self, user_id, start, end):
        calories = sum(m["food_values"][0]["calories"] for m in self.meals)
        protein = sum(m["food_values"][0]["protein_g"] for m in self.meals)
        return {"meals": len(self.meals), "calories": calories, "protein_g": protein, "carbs_g": 0, "fat_g": 0}, self.meals

    async def ensure_reminder_rows(self, user_id, defaults):
        for key, (_schedule, enabled) in defaults.items():
            self.reminder_rows.setdefault(key, enabled)
        return {key: self.reminder_rows[key] for key in defaults}


def meal_row(calories, protein=10):
    return {"name": "x", "food_values": [{"calories": calories, "protein_g": protein}]}


def service(repo, now=datetime(2026, 12, 17, 8, 0, tzinfo=TZ), state=None, special=()):
    return ReminderService(
        repo, state or RuntimeState(), "Asia/Jerusalem", special_abs_ids=special,
        now_fn=lambda: now, rng=random.Random(0),
    )


class ScheduleDefinitionTests(unittest.TestCase):
    def test_exactly_the_four_agreed_reminders(self):
        times = {r.key: r.time_text for r in REMINDERS}
        self.assertEqual(
            times,
            {"weigh_in": "08:00", "log_nudge": "13:30", "abs": "18:00", "daily_summary": "21:00"},
        )

    def test_abs_default_follows_profile_choice(self):
        self.assertFalse(default_settings(False)["abs"])
        self.assertTrue(default_settings(True)["abs"])
        self.assertTrue(all(v for k, v in default_settings(False).items() if k != "abs"))


class WeighInTests(unittest.TestCase):
    def test_sent_when_not_weighed_today(self):
        out = run(service(FakeRepo(weighed=False)).compose(42, "weigh_in"))
        self.assertEqual(out.text, WEIGH_IN_TEXT)

    def test_skipped_when_already_weighed(self):
        self.assertIsNone(run(service(FakeRepo(weighed=True)).compose(42, "weigh_in")))

    def test_checks_local_day_window(self):
        repo = FakeRepo()
        run(service(repo).compose(42, "weigh_in"))
        start, end = repo.windows[0]
        self.assertEqual(start, "2026-12-17T00:00:00+02:00")
        self.assertEqual(end, "2026-12-18T00:00:00+02:00")

    def test_unknown_user_skipped(self):
        self.assertIsNone(run(service(FakeRepo(user=False)).compose(42, "weigh_in")))


class LogNudgeTests(unittest.TestCase):
    def test_sent_when_nothing_logged(self):
        self.assertEqual(run(service(FakeRepo()).compose(42, "log_nudge")).text, LOG_NUDGE_TEXT)

    def test_skipped_when_a_meal_was_logged(self):
        self.assertIsNone(run(service(FakeRepo(meals=[meal_row(300)])).compose(42, "log_nudge")))


class DailySummaryTests(unittest.TestCase):
    def test_contains_real_numbers(self):
        out = run(service(FakeRepo(meals=[meal_row(600, 40), meal_row(900, 50)])).compose(42, "daily_summary"))
        self.assertIn("1,500 / 2,000", out.text)
        self.assertIn("נותרו 500", out.text)
        self.assertIn("90g / 150g", out.text)
        self.assertIn("ארוחות שנרשמו: 2", out.text)

    def test_over_target(self):
        out = run(service(FakeRepo(meals=[meal_row(2500)])).compose(42, "daily_summary"))
        self.assertIn("500 קק״ל מעל היעד", out.text)

    def test_no_meals_still_reports(self):
        out = run(service(FakeRepo()).compose(42, "daily_summary"))
        self.assertIn("לא נרשמו ארוחות", out.text)

    def test_skipped_without_plan(self):
        self.assertIsNone(run(service(FakeRepo(plan=False)).compose(42, "daily_summary")))


class AbsTests(unittest.TestCase):
    def test_sent_with_done_and_later_buttons(self):
        out = run(service(FakeRepo()).compose(42, "abs"))
        self.assertEqual(out.text, ABS_TEXT)
        buttons = [b.callback_data for row in out.reply_markup.inline_keyboard for b in row]
        self.assertEqual(buttons, ["abs_done", "abs_later"])

    def test_skipped_when_done_today(self):
        state = RuntimeState()
        state.abs_done_today[42] = date(2026, 12, 17)
        self.assertIsNone(run(service(FakeRepo(), state=state).compose(42, "abs")))
        self.assertIsNone(run(service(FakeRepo(), state=state).compose(42, "abs_later")))

    def test_done_yesterday_does_not_skip_today(self):
        state = RuntimeState()
        state.abs_done_today[42] = date(2026, 12, 16)
        self.assertIsNotNone(run(service(FakeRepo(), state=state).compose(42, "abs")))

    def test_personal_text_uses_profile_name_not_hardcoded(self):
        out = run(service(FakeRepo(name="נועה"), special=(42,)).compose(42, "abs"))
        # every personal template includes {name}
        self.assertIn("נועה", out.text)
        self.assertNotEqual(out.text, ABS_TEXT)

    def test_snooze_is_one_hour_and_not_past_23(self):
        # Jobs added before the scheduler starts are kept as pending jobs.
        svc = service(FakeRepo(), now=datetime(2026, 12, 17, 18, 0, tzinfo=TZ))
        run_at = svc.snooze_abs(42)
        self.assertEqual(run_at.hour, 19)
        self.assertIn("abs_later", svc.scheduled_keys(42))
        late = service(FakeRepo(), now=datetime(2026, 12, 17, 22, 30, tzinfo=TZ))
        self.assertIsNone(late.snooze_abs(42))


class SchedulingTests(unittest.TestCase):
    def _svc(self):
        return service(FakeRepo())

    def test_only_enabled_reminders_scheduled(self):
        svc = self._svc()
        svc.schedule_for_user(42, {"weigh_in": True, "log_nudge": False, "abs": False, "daily_summary": True})
        self.assertEqual(svc.scheduled_keys(42), ["daily_summary", "weigh_in"])

    def test_rescheduling_replaces_previous_jobs(self):
        svc = self._svc()
        svc.schedule_for_user(42, default_settings(True))
        svc.schedule_for_user(42, {"weigh_in": False, "log_nudge": False, "abs": True, "daily_summary": False})
        self.assertEqual(svc.scheduled_keys(42), ["abs"])

    def test_restore_respects_saved_choice_over_default(self):
        svc = self._svc()
        repo = FakeRepo()
        repo.reminder_rows = {"weigh_in": False}  # user turned it off earlier
        run(restore_user_reminders(repo, svc, {"id": "u1", "telegram_id": "42", "abs_workout": False}))
        self.assertEqual(svc.scheduled_keys(42), ["daily_summary", "log_nudge"])

    def test_settings_keyboard_has_toggle_per_reminder(self):
        kb = settings_keyboard(default_settings(False))
        data = [row[0].callback_data for row in kb.inline_keyboard]
        self.assertEqual(data, ["rem_toggle_weigh_in", "rem_toggle_log_nudge", "rem_toggle_abs", "rem_toggle_daily_summary", "rem_close"])


class DeliverTests(unittest.TestCase):
    def test_deliver_sends_and_skip_sends_nothing(self):
        sent = []

        async def send(**kwargs):
            sent.append(kwargs)

        svc = service(FakeRepo(weighed=True))
        svc.set_send_message(send)
        run(svc.deliver(42, "weigh_in"))
        self.assertEqual(sent, [])
        run(svc.deliver(42, "log_nudge"))
        self.assertEqual(sent[0]["chat_id"], 42)

    def test_send_failure_does_not_raise(self):
        async def send(**kwargs):
            raise RuntimeError("telegram down")

        svc = service(FakeRepo())
        svc.set_send_message(send)
        run(svc.deliver(42, "log_nudge"))


if __name__ == "__main__":
    unittest.main()
