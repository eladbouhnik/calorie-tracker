import asyncio
import unittest
from datetime import date, datetime
from zoneinfo import ZoneInfo

from calorie_tracker_bot.domain import DietPlan
from calorie_tracker_bot.health import HealthMonitor, admin_ids, retry_with_backoff
from calorie_tracker_bot.meal_calc import build_analysis, choose
from calorie_tracker_bot.onboarding import OnboardingDraft, OnboardingStep
from calorie_tracker_bot.runtime_state import PendingMeal, RuntimeState
from calorie_tracker_bot.state_store import StateStore
from tests.helpers import item, meal


class MemoryRepo:
    """Stands in for the bot_state table."""

    def __init__(self, fail=False):
        self.rows = {}
        self.fail = fail

    async def save_state(self, telegram_id, key, value):
        if self.fail:
            raise ConnectionError("down")
        self.rows[(str(telegram_id), key)] = value

    async def delete_state(self, telegram_id, key):
        if self.fail:
            raise ConnectionError("down")
        self.rows.pop((str(telegram_id), key), None)

    async def load_all_state(self):
        return [{"telegram_id": t, "key": k, "value": v} for (t, k), v in self.rows.items()]


TODAY = date(2026, 12, 17)


def restart(repo):
    """Simulate a restart: fresh memory, load from the table."""
    fresh = RuntimeState()
    asyncio.run(StateStore(repo, fresh, today_fn=lambda: TODAY).load())
    return fresh


class StatePersistenceTests(unittest.TestCase):
    def test_pending_meal_survives_restart(self):
        repo, state = MemoryRepo(), RuntimeState()
        store = StateStore(repo, state, today_fn=lambda: TODAY)
        m = meal(item(grams=150))
        override = datetime(2026, 12, 16, 12, 0, tzinfo=ZoneInfo("Asia/Jerusalem"))
        state.pending_meals[7] = PendingMeal(
            items=m, analysis=build_analysis(m, [choose(i, []) for i in m.items]),
            telegram_file_ids=["f1", "f2"], edit_food_id="food-9", consumed_at_override=override,
        )
        asyncio.run(store.pending_meal(7))

        restored = restart(repo).pending_meals[7]
        self.assertEqual(restored.analysis.calories, 195)
        self.assertEqual(restored.telegram_file_ids, ["f1", "f2"])
        self.assertEqual(restored.edit_food_id, "food-9")
        self.assertEqual(restored.consumed_at_override, override)

    def test_clearing_pending_meal_deletes_row(self):
        repo, state = MemoryRepo(), RuntimeState()
        store = StateStore(repo, state)
        m = meal(item())
        state.pending_meals[7] = PendingMeal(items=m, analysis=build_analysis(m, [choose(i, []) for i in m.items]))
        asyncio.run(store.pending_meal(7))
        state.pending_meals.pop(7)
        asyncio.run(store.pending_meal(7))
        self.assertEqual(repo.rows, {})

    def test_abs_done_today_survives_restart_but_expires_next_day(self):
        repo, state = MemoryRepo(), RuntimeState()
        state.abs_done_today[7] = TODAY
        asyncio.run(StateStore(repo, state).abs_done(7))
        self.assertEqual(restart(repo).abs_done_today[7], TODAY)

        state.abs_done_today[7] = date(2026, 12, 16)
        asyncio.run(StateStore(repo, state).abs_done(7))
        self.assertNotIn(7, restart(repo).abs_done_today)

    def test_onboarding_progress_survives_restart(self):
        repo, state = MemoryRepo(), RuntimeState()
        draft = OnboardingDraft(telegram_id="7", name="Dana", age=30)
        state.onboarding_drafts[7] = draft
        state.onboarding_steps[7] = OnboardingStep.HEIGHT
        asyncio.run(StateStore(repo, state).onboarding(7))
        fresh = restart(repo)
        self.assertEqual(fresh.onboarding_steps[7], OnboardingStep.HEIGHT)
        self.assertEqual(fresh.onboarding_drafts[7].name, "Dana")
        self.assertEqual(fresh.onboarding_drafts[7].age, 30)

    def test_password_step_survives_restart(self):
        repo, state = MemoryRepo(), RuntimeState()
        state.pending_password.add(7)
        asyncio.run(StateStore(repo, state).onboarding(7))
        self.assertIn(7, restart(repo).pending_password)

    def test_pending_plan_survives_restart(self):
        repo, state = MemoryRepo(), RuntimeState()
        state.pending_plans[7] = DietPlan(daily_calories=2100, protein_g=150, carbs_g=200, fat_g=70, plan_text="plan text here")
        asyncio.run(StateStore(repo, state).pending_plan(7))
        self.assertEqual(restart(repo).pending_plans[7].daily_calories, 2100)

    def test_write_failure_keeps_memory_and_does_not_raise(self):
        state = RuntimeState()
        state.abs_done_today[7] = TODAY
        asyncio.run(StateStore(MemoryRepo(fail=True), state).abs_done(7))
        self.assertEqual(state.abs_done_today[7], TODAY)

    def test_keepalive_row_ignored(self):
        repo = MemoryRepo()
        repo.rows[("0", "keepalive")] = {"at": "x"}
        self.assertEqual(restart(repo).pending_meals, {})


class HealthMonitorTests(unittest.TestCase):
    def test_alerts_once_when_down_and_once_on_recovery(self):
        sent = []

        async def scenario():
            monitor = HealthMonitor(failure_threshold=3)

            async def notify(text):
                sent.append(text)

            monitor.set_notifier(notify)
            for _ in range(5):
                monitor.record_failure("supabase", ConnectionError("refused"))
            self.assertTrue(monitor.is_down("supabase"))
            monitor.record_success("supabase")
            monitor.record_success("supabase")
            await asyncio.sleep(0)

        asyncio.run(scenario())
        self.assertEqual(len(sent), 2)
        self.assertIn("לא עונה", sent[0])
        self.assertIn("חזר לעבוד", sent[1])

    def test_isolated_failures_do_not_alert(self):
        sent = []

        async def scenario():
            monitor = HealthMonitor(failure_threshold=3)

            async def notify(text):
                sent.append(text)

            monitor.set_notifier(notify)
            for _ in range(4):
                monitor.record_failure("openai", "timeout")
                monitor.record_success("openai")
            await asyncio.sleep(0)

        asyncio.run(scenario())
        self.assertEqual(sent, [])

    def test_retry_with_backoff_doubles_and_caps(self):
        delays, calls = [], {"n": 0}

        async def fake_sleep(seconds):
            delays.append(seconds)

        async def flaky():
            calls["n"] += 1
            if calls["n"] < 6:
                raise ConnectionError("supabase unreachable")
            return "ok"

        result = asyncio.run(retry_with_backoff(flaky, what="t", initial_delay=2, max_delay=20, sleep=fake_sleep))
        self.assertEqual(result, "ok")
        self.assertEqual(delays, [2, 4, 8, 16, 20])

    def test_retry_gives_up_after_max_attempts(self):
        async def fake_sleep(seconds):
            pass

        async def always_fail():
            raise ConnectionError("x")

        with self.assertRaises(ConnectionError):
            asyncio.run(retry_with_backoff(always_fail, what="t", max_attempts=3, sleep=fake_sleep))

    def test_admin_ids_merged_without_duplicates(self):
        self.assertEqual(admin_ids([1, 2], [2, 3]), [1, 2, 3])


if __name__ == "__main__":
    unittest.main()
