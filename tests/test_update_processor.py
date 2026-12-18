import asyncio
import unittest

from calorie_tracker_bot.update_processor import PerUserUpdateProcessor


class _User:
    def __init__(self, uid):
        self.id = uid


class _Update:
    def __init__(self, uid):
        self.effective_user = _User(uid)


class PerUserOrderingTests(unittest.TestCase):
    def test_same_user_sequential_other_users_parallel(self):
        events = []

        async def work(name, delay):
            events.append(f"{name}-start")
            await asyncio.sleep(delay)
            events.append(f"{name}-end")

        async def scenario():
            processor = PerUserUpdateProcessor(8)
            await asyncio.gather(
                processor.do_process_update(_Update(1), work("a1", 0.05)),
                processor.do_process_update(_Update(1), work("a2", 0.0)),
                processor.do_process_update(_Update(2), work("b1", 0.0)),
            )

        asyncio.run(scenario())
        # user 1's second update waits for the first; user 2 isn't blocked by user 1
        self.assertLess(events.index("a1-end"), events.index("a2-start"))
        self.assertLess(events.index("b1-end"), events.index("a1-end"))


if __name__ == "__main__":
    unittest.main()
