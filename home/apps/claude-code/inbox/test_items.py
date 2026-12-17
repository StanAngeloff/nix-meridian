import json
import unittest
from datetime import datetime

import items

RECORD = {
    "key": "acme/webapp#123",
    "title": "Speed up the export",
    "revision": "2026-12-01T10:04:43Z",
    "session": {
        "checkout": "/srv/code/webapp",
        "name": "x-review-pr-123",
        "prompt": "/review acme/webapp#123",
        "profile": "work",
    },
    "confirm": ["claude-inbox", "screen", "github-reviews"],
    "details": {"number": 123},
}


class ParseTest(unittest.TestCase):
    def test_an_item_and_its_record(self):
        ((record, item),), rejected = items.parse(json.dumps(RECORD) + "\n\n")
        self.assertEqual(rejected, [])
        self.assertEqual(record, RECORD)
        self.assertEqual(item.key, "acme/webapp#123")
        self.assertEqual(item.revision, items.timestamp("2026-12-01T10:04:43Z"))
        self.assertIsNone(item.answered_at)
        self.assertEqual(item.session.profile, "work")
        self.assertIsNone(item.session.output)
        self.assertEqual(item.confirm, ["claude-inbox", "screen", "github-reviews"])
        self.assertEqual(item.details, {"number": 123})
        self.assertEqual(item.tone, "")

    def test_a_tone_tints_the_label(self):
        self.assertEqual(items.from_record(RECORD | {"tone": "good"}).tone, "good")

    def test_without_a_screen_it_starts_at_once(self):
        record = RECORD | {"confirm": None}
        self.assertIsNone(items.from_record(record).confirm)

    def test_a_time_without_a_zone_is_local_time(self):
        moment = items.timestamp("2026-12-01T10:00:00")
        self.assertIsNotNone(moment.tzinfo)
        self.assertEqual(moment.replace(tzinfo=None), datetime(2026, 12, 1, 10, 0))

    def test_lines_that_are_no_items_are_set_aside(self):
        broken = [
            "not json",
            json.dumps({"key": "a"}),
            json.dumps(
                RECORD | {"session": RECORD["session"] | {"checkout": "relative"}}
            ),
            json.dumps(RECORD | {"key": ""}),
            json.dumps(RECORD | {"session": RECORD["session"] | {"name": "   "}}),
        ]
        found, rejected = items.parse("\n".join(broken + [json.dumps(RECORD)]))
        self.assertEqual([item.key for _, item in found], ["acme/webapp#123"])
        self.assertEqual(len(rejected), 5)


if __name__ == "__main__":
    unittest.main()
