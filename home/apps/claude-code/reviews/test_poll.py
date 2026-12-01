import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import github
import poll
import sessions

CONFIG = poll.Config(
    repositories={
        "acme/webapp": poll.Repository(
            "/srv/code/webapp",
            "x-review-pr-{{number}}",
            "/review {{repository}}#{{number}}",
            "work",
        ),
        "acme/tools": poll.Repository(
            "/srv/code/tools/",
            "x-review-pr-tools-{{number}}",
            "/check {{number}}",
            None,
        ),
    },
    command="/nix/store/x-claude-reviews/bin/claude-reviews",
    tools={},
)
T = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)


def pr(
    requested=T,
    eyes=None,
    repository="acme/webapp",
    title="Fix [sc-4242] things\nnow",
) -> github.PullRequest:
    return github.PullRequest(
        repository, 123, title, "https://x", "author", requested, eyes
    )


def past(at: datetime) -> sessions.Session:
    return sessions.Session("id", "x-review-pr-123", False, at)


class ShouldOfferTest(unittest.TestCase):
    def test_a_request_nothing_answered(self):
        self.assertTrue(poll.should_offer(pr(), None, [], False))

    def test_answered_by_an_offer_eyes_or_a_session_after_it(self):
        later = T + timedelta(minutes=5)
        self.assertFalse(poll.should_offer(pr(), later, [], False))
        self.assertFalse(poll.should_offer(pr(eyes=later), None, [], False))
        self.assertFalse(poll.should_offer(pr(), None, [past(later)], False))

    def test_a_request_after_all_of_them_is_offered_again(self):
        earlier = T - timedelta(days=1)
        self.assertTrue(
            poll.should_offer(pr(eyes=earlier), earlier, [past(earlier)], False)
        )

    def test_never_while_a_session_runs_or_its_window_is_open(self):
        running = sessions.Session("id", "x-review-pr-123", True, T - timedelta(days=2))
        self.assertFalse(poll.should_offer(pr(), None, [running], False))
        self.assertFalse(poll.should_offer(pr(), None, [], True))


class NamesTest(unittest.TestCase):
    def test_session_and_prompt_per_repository(self):
        self.assertEqual(
            poll.session_name(CONFIG, "acme/tools", 7), "x-review-pr-tools-7"
        )
        self.assertEqual(
            poll.prompt(CONFIG, "acme/tools", 7),
            "/check 7",
        )
        self.assertEqual(poll.prompt(CONFIG, "acme/webapp", 7), "/review acme/webapp#7")
        # Text in braces of its own stays as written.
        self.assertEqual(poll.fill("{x} {{number}}", "acme/webapp", 7), "{x} 7")

    def test_window_name_as_cc_names_it(self):
        self.assertEqual(
            poll.window_name(CONFIG, pr()),
            "webapp@x-review-pr-123[Fix (sc-4242) things now]",
        )
        self.assertTrue(
            poll.window_name(CONFIG, pr(repository="acme/tools")).startswith(
                "tools@x-review-pr-tools-123["
            )
        )

    def test_a_window_open_for_the_session(self):
        names = [
            "webapp@x-review-pr-1230[Other]",
            "-- Inbox --",
            "nix-meridian@x-cc-iwa",
        ]
        self.assertFalse(poll.window_open(names, "x-review-pr-123"))
        self.assertTrue(
            poll.window_open(names + ["webapp@x-review-pr-123[Fix]"], "x-review-pr-123")
        )
        self.assertTrue(
            poll.window_open(["webapp@x-review-pr-123#2"], "x-review-pr-123")
        )


class OfferTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.offers = Path(self.directory.name) / "offers"

    def tearDown(self):
        self.directory.cleanup()

    def test_one_file_per_pull_request_named_for_it(self):
        path = poll.offer_path(self.offers, "acme/webapp#123")
        self.assertEqual(path.parent, self.offers)
        self.assertRegex(path.name, r"^acme-webapp-123-[0-9a-f]{12}\.json$")
        self.assertEqual(path, poll.offer_path(self.offers, "acme/webapp#123"))
        # Two references that make the same slug still get files of their own.
        self.assertNotEqual(path, poll.offer_path(self.offers, "acme-webapp/123#"))

    def test_a_long_reference_is_cut_and_keeps_its_hash(self):
        name = poll.offer_path(self.offers, "acme/" + "w" * 200 + "#1").name
        self.assertEqual(len(name), poll.SLUG_LENGTH + len("-") + 12 + len(".json"))

    def test_round_trip(self):
        now = datetime.now(timezone.utc).replace(microsecond=0)
        poll.write_offer(self.offers, pr(), now)
        self.assertEqual(poll.read_offer(self.offers, "acme/webapp#123"), now)
        self.assertIsNone(poll.read_offer(self.offers, "acme/webapp#124"))
        self.assertEqual(sorted(p.suffix for p in self.offers.iterdir()), [".json"])

    def test_a_broken_file_is_no_offer(self):
        path = poll.offer_path(self.offers, "acme/webapp#123")
        path.parent.mkdir(parents=True)
        for text in ("{", "[]", '{"offered_at": 1}'):
            path.write_text(text)
            self.assertIsNone(poll.read_offer(self.offers, "acme/webapp#123"))

    def test_old_offers_are_forgotten(self):
        now = datetime.now(timezone.utc)
        poll.write_offer(self.offers, pr(), now)
        poll.write_offer(self.offers, pr(repository="acme/tools"), now)
        old = poll.offer_path(self.offers, "acme/tools#123")
        forty_days = (now - timedelta(days=40)).timestamp()
        os.utime(old, (forty_days, forty_days))
        poll.forget_old_offers(self.offers, now)
        self.assertEqual(
            [p.name for p in self.offers.iterdir()],
            [poll.offer_path(self.offers, "acme/webapp#123").name],
        )

    def test_load_config(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            raw = {
                "repositories": {
                    "acme/webapp": {
                        "checkout": "/c",
                        "session": "x-review-pr-{{number}}",
                        "prompt": "p {{number}}",
                        "profile": None,
                    }
                },
                "command": "/bin/claude-reviews",
                "tools": {"rg": "/bin/rg"},
                "pythonPath": [],
            }
            path.write_text(json.dumps(raw))
            config = poll.load_config(path)
            self.assertEqual(config.repositories["acme/webapp"].checkout, "/c")
            self.assertIsNone(config.repositories["acme/webapp"].profile)
            self.assertEqual(config.tools["rg"], "/bin/rg")


if __name__ == "__main__":
    unittest.main()
