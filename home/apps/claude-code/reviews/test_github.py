import unittest

import github


def event(at: str, reviewer: dict | None) -> dict:
    return {"createdAt": at, "requestedReviewer": reviewer}


def node(
    number: int,
    events: list[dict],
    reactions: list[dict] = (),
    created: str = "2026-12-01T08:00:00Z",
) -> dict:
    return {
        "number": number,
        "title": f"Title {number}",
        "url": f"https://github.com/acme/webapp/pull/{number}",
        "createdAt": created,
        "author": {"login": "author"},
        "repository": {"nameWithOwner": "acme/webapp"},
        "reactions": {"nodes": list(reactions)},
        "timelineItems": {"nodes": events},
    }


def response(*nodes: dict) -> dict:
    return {"data": {"viewer": {"login": "stan"}, "search": {"nodes": list(nodes)}}}


class ParseTest(unittest.TestCase):
    def test_the_latest_request_for_stan_or_a_team_counts(self):
        (pr,) = github.parse(
            response(
                node(
                    1,
                    [
                        event(
                            "2026-12-01T09:00:00Z",
                            {"__typename": "User", "login": "stan"},
                        ),
                        event("2026-12-01T10:00:00Z", {"__typename": "Team"}),
                        event(
                            "2026-12-01T11:00:00Z",
                            {"__typename": "User", "login": "someone"},
                        ),
                    ],
                )
            )
        )
        self.assertEqual(pr.requested_at, github.timestamp("2026-12-01T10:00:00Z"))
        self.assertEqual(pr.reference, "acme/webapp#1")

    def test_without_a_request_event_the_pull_request_is_the_request(self):
        (pr,) = github.parse(
            response(
                node(
                    2,
                    [event("2026-12-01T09:00:00Z", None)],
                    created="2026-11-30T12:00:00Z",
                )
            )
        )
        self.assertEqual(pr.requested_at, github.timestamp("2026-11-30T12:00:00Z"))

    def test_only_stans_eyes_count(self):
        reactions = [
            {"createdAt": "2026-12-01T12:00:00Z", "user": {"login": "someone"}},
            {"createdAt": "2026-12-01T11:00:00Z", "user": {"login": "stan"}},
        ]
        (pr,) = github.parse(response(node(3, [], reactions)))
        self.assertEqual(pr.eyes_at, github.timestamp("2026-12-01T11:00:00Z"))
        (pr,) = github.parse(response(node(4, [], reactions[:1])))
        self.assertIsNone(pr.eyes_at)

    def test_empty_search_nodes_are_skipped(self):
        self.assertEqual(github.parse(response({})), [])

    def test_search_terms(self):
        self.assertEqual(
            github.search_terms(["acme/webapp", "acme/tools"]),
            "is:pr is:open review-requested:@me -is:draft repo:acme/webapp repo:acme/tools",
        )


if __name__ == "__main__":
    unittest.main()
