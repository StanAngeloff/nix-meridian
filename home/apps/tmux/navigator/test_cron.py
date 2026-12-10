import os
import time
import unittest
from datetime import datetime

import cron


def at(text):
    return datetime.fromisoformat(text).timestamp()


def next_match(expression, after):
    found = cron.next_after(expression, at(after))
    return (
        datetime.fromtimestamp(found).isoformat(sep=" ", timespec="minutes")
        if found
        else None
    )


class NextAfterTest(unittest.TestCase):
    def setUp(self):
        self.zone = os.environ.get("TZ")
        os.environ["TZ"] = "UTC"
        time.tzset()

    def tearDown(self):
        if self.zone is None:
            del os.environ["TZ"]
        else:
            os.environ["TZ"] = self.zone
        time.tzset()

    def test_the_match_comes_strictly_after_the_moment(self):
        self.assertEqual(
            next_match("*/15 * * * *", "2026-12-10 12:15:00"), "2026-12-10 12:30"
        )
        self.assertEqual(
            next_match("*/15 * * * *", "2026-12-10 12:14:59"), "2026-12-10 12:15"
        )

    def test_a_one_shot_expression_matches_its_one_minute(self):
        self.assertEqual(
            next_match("30 18 10 12 *", "2026-12-10 09:50"), "2026-12-10 18:30"
        )
        self.assertEqual(
            next_match("30 18 10 12 *", "2026-12-10 18:30"), "2027-12-10 18:30"
        )

    def test_ranges_steps_and_lists(self):
        self.assertEqual(
            next_match("10-20/5 9,17 * * *", "2026-12-10 09:16"), "2026-12-10 09:20"
        )
        self.assertEqual(
            next_match("10-20/5 9,17 * * *", "2026-12-10 09:21"), "2026-12-10 17:10"
        )

    def test_weekdays_skip_the_weekend_and_seven_is_sunday(self):
        # 2026-12-11 is a Friday.
        self.assertEqual(
            next_match("0 9 * * 1-5", "2026-12-11 10:00"), "2026-12-14 09:00"
        )
        self.assertEqual(
            next_match("0 9 * * 7", "2026-12-11 10:00"), "2026-12-13 09:00"
        )

    def test_with_both_day_fields_restricted_either_one_matches(self):
        # The 15th, or any Monday: Monday 14 December comes first.
        self.assertEqual(
            next_match("0 0 15 * 1", "2026-12-11 10:00"), "2026-12-14 00:00"
        )

    def test_a_29_february_is_found_years_ahead(self):
        self.assertEqual(
            next_match("0 0 29 2 *", "2026-12-10 00:00"), "2028-02-29 00:00"
        )

    def test_an_expression_it_cannot_read_gives_nothing(self):
        for expression in (
            "@hourly",
            "* * * *",
            "60 * * * *",
            "*/0 * * * *",
            "5-1 * * * *",
            "0 0 31 2 *",
        ):
            self.assertIsNone(next_match(expression, "2026-12-10 00:00"), expression)


if __name__ == "__main__":
    unittest.main()
