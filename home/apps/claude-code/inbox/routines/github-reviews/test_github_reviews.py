import unittest

import draw
import items
import github_reviews
import github_reviews_screen

REPOSITORIES = {
    "acme/webapp": {
        "checkout": "/srv/code/webapp",
        "session": "x-review-pr-{{number}}+",
        "prompt": "/review {{repository}}#{{number}} {keep}",
        "profile": "work",
    },
    "acme/tools": {
        "checkout": "/srv/code/tools",
        "session": "x-review-pr-tools-{{number}}+",
        "prompt": "/check {{number}}",
        "profile": None,
    },
}


def event(at: str, reviewer: dict | None) -> dict:
    return {"createdAt": at, "requestedReviewer": reviewer}


def node(
    number=123,
    repository="acme/webapp",
    events=(),
    reactions=(),
    created="2026-12-01T08:00:00Z",
    reviews=(),
) -> dict:
    return {
        "number": number,
        "title": "[sc-4242] Speed up the export",
        "url": f"https://github.com/{repository}/pull/{number}",
        "body": "Intro",
        "createdAt": created,
        "additions": 12,
        "deletions": 3,
        "changedFiles": 2,
        "headRefName": "sc-4242/faster-export",
        "baseRefName": "main",
        "author": {"login": "alice"},
        "repository": {"nameWithOwner": repository},
        "reactions": {"nodes": list(reactions)},
        "reviews": {"nodes": list(reviews)},
        "timelineItems": {"nodes": list(events)},
    }


def response(*nodes: dict) -> dict:
    return {"data": {"viewer": {"login": "stan"}, "search": {"nodes": list(nodes)}}}


def one(*nodes: dict) -> items.Item:
    (record,) = github_reviews.to_items(
        response(*nodes), REPOSITORIES, ["claude-inbox", "screen", "github-reviews"]
    )
    return items.from_record(record)


class ItemsTest(unittest.TestCase):
    def test_the_latest_request_naming_stan_is_the_revision(self):
        events = [
            event("2026-12-01T09:00:00Z", {"__typename": "User", "login": "stan"}),
            event("2026-12-01T10:00:00Z", {"__typename": "User", "login": "stan"}),
            event("2026-12-01T11:00:00Z", {"__typename": "Team"}),
            event("2026-12-01T12:00:00Z", {"__typename": "User", "login": "someone"}),
        ]
        item = one(node(events=events))
        self.assertEqual(item.revision, items.timestamp("2026-12-01T10:00:00Z"))
        self.assertEqual(item.key, "acme/webapp#123")

    def test_a_request_after_a_review_of_stans_is_a_re_review(self):
        events = [
            event("2026-12-01T09:00:00Z", {"__typename": "User", "login": "stan"}),
            event("2026-12-01T15:00:00Z", {"__typename": "User", "login": "stan"}),
        ]
        reviewed = {"submittedAt": "2026-12-01T12:00:00Z", "author": {"login": "stan"}}
        theirs = {"submittedAt": "2026-12-01T13:00:00Z", "author": {"login": "alice"}}
        item = one(node(events=events, reviews=[reviewed, theirs]))
        self.assertEqual(
            (item.heading, item.label),
            ("Re-review requested", "re-review request #123"),
        )
        # A review of his only after the latest request is no request to review again.
        first = one(node(events=events[:1], reviews=[theirs, reviewed]))
        self.assertEqual(
            (first.heading, first.label), ("Review requested", "review request #123")
        )

    def test_without_a_request_event_the_pull_request_is_the_request(self):
        item = one(
            node(
                events=[event("2026-12-01T09:00:00Z", None)],
                created="2026-11-30T12:00:00Z",
            )
        )
        self.assertEqual(item.revision, items.timestamp("2026-11-30T12:00:00Z"))

    def test_only_stans_eyes_answer_it(self):
        reactions = [
            {"createdAt": "2026-12-01T12:00:00Z", "user": {"login": "someone"}},
            {"createdAt": "2026-12-01T11:00:00Z", "user": {"login": "stan"}},
        ]
        self.assertEqual(
            one(node(reactions=reactions)).answered_at,
            items.timestamp("2026-12-01T11:00:00Z"),
        )
        self.assertIsNone(one(node(reactions=reactions[:1])).answered_at)

    def test_the_session_from_the_repositorys_entry(self):
        item = one(node())
        self.assertEqual(item.session.name, "x-review-pr-123+")
        self.assertEqual(item.session.prompt, "/review acme/webapp#123 {keep}")
        self.assertEqual(item.session.profile, "work")
        self.assertEqual(item.label, "review request #123")
        self.assertEqual(item.confirm, ["claude-inbox", "screen", "github-reviews"])
        tools = one(node(number=7, repository="acme/tools"))
        self.assertEqual(
            (tools.session.name, tools.session.prompt),
            ("x-review-pr-tools-7+", "/check 7"),
        )

    def test_an_unwatched_repository_and_empty_nodes_are_left_out(self):
        found = github_reviews.to_items(
            response({}, node(repository="other/thing")), REPOSITORIES, []
        )
        self.assertEqual(found, [])

    def test_search_terms(self):
        self.assertEqual(
            github_reviews.search_terms(["acme/webapp", "acme/tools"]),
            "is:pr is:open user-review-requested:@me -is:draft repo:acme/webapp repo:acme/tools",
        )


class ScreenTest(unittest.TestCase):
    def test_draws_the_pull_request_as_it_did(self):
        (record,) = github_reviews.to_items(response(node()), REPOSITORIES, [])
        request = {
            "item": record["details"]
            | {
                "title": record["title"],
                "heading": "Review requested",
                "key": record["key"],
            },
            "session": {"name": "x-review-pr-123", "state": "none"},
            "profiles": ["work", "personal"],
            "profile": "work",
        }
        canvas = github_reviews_screen.ReviewScreen(request).paint(100, 30)
        rows = [canvas.text(y) for y in range(30)]
        self.assertIn("Review requested", rows[0])
        self.assertIn("acme/webapp #123", rows[2])
        self.assertTrue(
            rows[3][draw.CONTENT_X :].startswith("[sc-4242] Speed up the export")
        )
        self.assertIn("@alice", rows[4])
        self.assertIn("+12 −3 · 2 files · sc-4242/faster-export → main", rows[4])
        self.assertIn("https://github.com/acme/webapp/pull/123", rows[5])
        self.assertIn("Intro", rows[7])
        self.assertTrue(rows[26].startswith("   ├─ work  personal"))
        self.assertTrue(rows[27].startswith("   └─ x-review-pr-123"))
        self.assertIn("start review", rows[29])
        # links.json lies beside links.py in the navigator's package, which the tests run with, so the story links.
        self.assertEqual(
            canvas.cells[3][draw.CONTENT_X + 1][4],
            "https://app.shortcut.com/story/4242",
        )


if __name__ == "__main__":
    unittest.main()
