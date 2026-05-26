import unittest
from datetime import datetime, timedelta, timezone

from calorie_tracker_bot.halavi import get_halavi_status


class HalaviTests(unittest.TestCase):
    def test_no_meat_allows_dairy(self):
        status = get_halavi_status(None)
        self.assertTrue(status.can_eat_dairy)
        self.assertIsNone(status.remaining)

    def test_under_six_hours_blocks_dairy(self):
        now = datetime(2026, 5, 13, 12, 0, tzinfo=timezone.utc)
        latest = now - timedelta(hours=5, minutes=59)
        status = get_halavi_status(latest, now)
        self.assertFalse(status.can_eat_dairy)
        self.assertIsNotNone(status.remaining)

    def test_exactly_six_hours_allows_dairy(self):
        now = datetime(2026, 5, 13, 12, 0, tzinfo=timezone.utc)
        latest = now - timedelta(hours=6)
        status = get_halavi_status(latest, now)
        self.assertTrue(status.can_eat_dairy)

    def test_over_six_hours_allows_dairy(self):
        now = datetime(2026, 5, 13, 12, 0, tzinfo=timezone.utc)
        latest = now - timedelta(hours=7)
        status = get_halavi_status(latest, now)
        self.assertTrue(status.can_eat_dairy)


if __name__ == "__main__":
    unittest.main()
