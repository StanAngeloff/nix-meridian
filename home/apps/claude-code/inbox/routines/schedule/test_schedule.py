import shutil
import unittest
from datetime import datetime, timezone

import items
import schedule

ANALYZE = shutil.which("systemd-analyze") or "systemd-analyze"


def entry(at=("*-*-* 10:00",), drift=3000) -> dict:
    schedule = {"at": list(at)}
    if drift is not None:
        schedule["maximum-drift-seconds"] = drift
    return {
        "name": "report",
        "title": "Daily report",
        "prompt": "/report Write it to {{output}}",
        "output": "/srv/reports/{{run}}.md",
        "triggers": {"schedule": schedule},
        "session": {"cwd": "/srv/code/webapp", "profile": "work", "prefix": "x-"},
    }


def epoch(text: str) -> int:
    return int(datetime.fromisoformat(text).timestamp())


class StampTest(unittest.TestCase):
    def test_by_the_timer_the_slot_is_the_stamp(self):
        slot = epoch("2026-12-01T10:00:00+00:00")
        expected = datetime.fromtimestamp(slot).strftime("%Y-%m-%dT%H:%M")
        at = [f"*-*-* {datetime.fromtimestamp(slot):%H:%M}"]
        self.assertEqual(schedule.stamp(entry(at), slot + 600, True, ANALYZE), expected)

    def test_a_slot_further_back_than_the_drift_is_skipped(self):
        slot = epoch("2026-12-01T10:00:00+00:00")
        at = [f"*-*-* {datetime.fromtimestamp(slot):%H:%M}"]
        self.assertIsNone(
            schedule.stamp(entry(at, drift=60), slot + 3600, True, ANALYZE)
        )

    def test_without_a_drift_every_missed_slot_runs(self):
        slot = epoch("2026-12-01T10:00:00+00:00")
        at = [f"*-*-* {datetime.fromtimestamp(slot):%H:%M}"]
        expected = datetime.fromtimestamp(slot).strftime("%Y-%m-%dT%H:%M")
        self.assertEqual(
            schedule.stamp(entry(at, drift=None), slot + 7200, True, ANALYZE), expected
        )


# What systemd 260's calendar lists, from a base time before two slots, in three zones.
SOFIA = """    Next elapse: Tue 2025-12-02 10:00:00 EET
       (in UTC): Tue 2025-12-02 08:00:00 UTC
       From now: 11 months 29 days ago
   Iteration #2: Wed 2025-12-03 10:00:00 EET
       (in UTC): Wed 2025-12-03 08:00:00 UTC
"""
UTC = """    Next elapse: Tue 2025-12-02 10:00:00 UTC
       From now: 11 months 29 days ago
   Iteration #2: Wed 2025-12-03 10:00:00 UTC
"""
REYKJAVIK = UTC.replace(" UTC", " GMT")


class SlotsTest(unittest.TestCase):
    def test_slots_in_utc_from_every_zone(self):
        first, second = epoch("2025-12-02T08:00:00+00:00"), epoch(
            "2025-12-03T08:00:00+00:00"
        )
        self.assertEqual(schedule.utc_slots(SOFIA), [first, second])
        ten, ten_next = epoch("2025-12-02T10:00:00+00:00"), epoch(
            "2025-12-03T10:00:00+00:00"
        )
        self.assertEqual(schedule.utc_slots(UTC), [ten, ten_next])
        self.assertEqual(schedule.utc_slots(REYKJAVIK), [ten, ten_next])

    def test_the_latest_of_several_slots_in_the_span(self):
        now = epoch("2026-12-01T10:47:00+00:00")
        slot = epoch("2026-12-01T10:40:00+00:00")
        expected = datetime.fromtimestamp(slot).strftime("%Y-%m-%dT%H:%M")
        self.assertEqual(
            schedule.stamp(entry(["*:0/10"], drift=3600), now, True, ANALYZE), expected
        )

    def test_a_run_by_hand_carries_its_seconds(self):
        now = epoch("2026-12-01T11:03:20+00:00")
        self.assertEqual(
            schedule.stamp(entry(), now, False, ANALYZE),
            datetime.fromtimestamp(now).strftime("%Y-%m-%dT%H:%M:%S"),
        )


class ItemTest(unittest.TestCase):
    def test_the_run_as_an_item_started_at_once(self):
        record = schedule.to_item(entry(), "2026-12-01T10:00")
        item = items.from_record(record)
        self.assertEqual(item.key, "report@2026-12-01T10:00")
        self.assertEqual(item.title, "Daily report")
        self.assertIsNone(item.confirm)
        self.assertEqual(item.session.name, "x-report-2026-12-01T10:00")
        self.assertEqual(item.session.output, "/srv/reports/2026-12-01T10:00.md")
        self.assertEqual(
            item.session.prompt, "/report Write it to /srv/reports/2026-12-01T10:00.md"
        )
        self.assertEqual(
            item.revision.astimezone(timezone.utc),
            datetime(2026, 12, 1, 10, 0).astimezone(timezone.utc),
        )

    def test_without_a_title_or_an_output(self):
        record = schedule.to_item(
            entry() | {"title": None, "output": None}, "2026-12-01T10:00"
        )
        item = items.from_record(record)
        self.assertEqual(item.title, "report")
        self.assertIsNone(item.session.output)
        self.assertEqual(item.session.prompt, "/report Write it to ")


if __name__ == "__main__":
    unittest.main()
