import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import offers


class OfferTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.offers = Path(self.directory.name) / "github-reviews"

    def tearDown(self):
        self.directory.cleanup()

    def test_one_file_per_item_named_for_its_key(self):
        path = offers.path(self.offers, "acme/webapp#123")
        self.assertEqual(path.parent, self.offers)
        self.assertRegex(path.name, r"^acme-webapp-123-[0-9a-f]{12}\.json$")
        self.assertEqual(path, offers.path(self.offers, "acme/webapp#123"))
        # Two keys that make the same slug still get files of their own.
        self.assertNotEqual(path, offers.path(self.offers, "acme-webapp/123#"))

    def test_a_long_key_is_cut_and_keeps_its_hash(self):
        name = offers.path(self.offers, "acme/" + "w" * 200 + "#1").name
        self.assertEqual(len(name), offers.SLUG_LENGTH + len("-") + 12 + len(".json"))

    def test_round_trip_with_the_session_started(self):
        now = datetime.now(timezone.utc).replace(microsecond=0)
        path = offers.path(self.offers, "acme/webapp#123")
        offers.write(path, {"key": "acme/webapp#123"}, now)
        offer = offers.read(self.offers, "acme/webapp#123")
        self.assertEqual(
            (offer.record, offer.offered_at, offer.session_id),
            ({"key": "acme/webapp#123"}, now, ""),
        )
        offers.write(path, offer.record, offer.offered_at, "abc")
        self.assertEqual(offers.read(self.offers, "acme/webapp#123").session_id, "abc")
        self.assertIsNone(offers.read(self.offers, "acme/webapp#124"))
        self.assertEqual(sorted(p.suffix for p in self.offers.iterdir()), [".json"])
        self.assertEqual(
            [o.record["key"] for o in offers.every(self.offers)], ["acme/webapp#123"]
        )

    def test_the_polls_sessions_and_the_chosen_profile_are_kept(self):
        now = datetime.now(timezone.utc).replace(microsecond=0)
        path = offers.path(self.offers, "acme/webapp#123")
        known = [{"id": "old", "name": "x-review-pr-123", "active_at": now.isoformat()}]
        offers.write(path, {}, now, "abc", "personal", known)
        offer = offers.load(path)
        self.assertEqual(
            (offer.session_id, offer.profile, offer.sessions),
            ("abc", "personal", known),
        )

    def test_a_broken_file_is_no_offer(self):
        path = offers.path(self.offers, "acme/webapp#123")
        path.parent.mkdir(parents=True)
        for text in (
            "{",
            "[]",
            '{"item": {}, "offered_at": 1}',
            '{"offered_at": "2026-12-01"}',
        ):
            path.write_text(text)
            self.assertIsNone(offers.read(self.offers, "acme/webapp#123"))

    def test_old_offers_are_forgotten(self):
        now = datetime.now(timezone.utc)
        kept = offers.path(self.offers, "acme/webapp#123")
        old = offers.path(self.offers, "acme/tools#7")
        offers.write(kept, {}, now)
        offers.write(old, {}, now)
        forty_days = (now - timedelta(days=40)).timestamp()
        os.utime(old, (forty_days, forty_days))
        offers.forget_old(self.offers, now)
        self.assertEqual([p.name for p in self.offers.iterdir()], [kept.name])


if __name__ == "__main__":
    unittest.main()
