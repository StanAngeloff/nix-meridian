import unittest

import items
import github_feedback
import github_feedback_screen

REPOSITORIES = {
    "acme/webapp": {
        "checkout": "/srv/code/webapp",
        "journals": "/srv/journals",
        "session": "{{story}}+finish",
        "prompts": {
            "withJournal": "/finish {{journal}} #{{number}} has received {{verdict}}",
            "withoutJournal": None,
        },
        "profile": "work",
    },
}
JOURNALS = [
    "chore-tidy-logs",
    "pr-123-hotfix",
    "sc-4242-faster-export",
    "sc-5150+5151",
    "sc-5151-split-imports",
    "sc-42420-other",
]


def review(login: str, state: str, at: str, kind: str = "User") -> dict:
    return {
        "state": state,
        "submittedAt": at,
        "author": {"__typename": kind, "login": login},
    }


def node(
    reviews=(),
    comments=(),
    number=77,
    head="sc-4242/faster-export",
    title="[sc-4242] Speed up the export",
    body="",
    repository="acme/webapp",
) -> dict:
    return {
        "number": number,
        "title": title,
        "url": f"https://github.com/{repository}/pull/{number}",
        "body": body,
        "headRefName": head,
        "repository": {"nameWithOwner": repository},
        "reviews": {"nodes": list(reviews)},
        "comments": {"nodes": list(comments)},
    }


def response(*nodes: dict) -> dict:
    return {"data": {"viewer": {"login": "stan"}, "search": {"nodes": list(nodes)}}}


# An entry with a prompt for a pull request no journal is named for.
UNLINKED = {
    "acme/webapp": REPOSITORIES["acme/webapp"]
    | {
        "prompts": REPOSITORIES["acme/webapp"]["prompts"]
        | {
            "withoutJournal": "/finish {{repository}}#{{number}} has received {{verdict}}."
            " This work doesn't have a dedicated journal. Look for ongoing work that mentions it."
        }
    }
}


def records(*nodes: dict, journals=JOURNALS, repositories=REPOSITORIES) -> list[dict]:
    return github_feedback.to_items(
        response(*nodes),
        repositories,
        ["claude-inbox", "screen", "github-feedback"],
        lambda _: list(journals),
    )


def one(*nodes: dict, journals=JOURNALS, repositories=REPOSITORIES) -> items.Item:
    (record,) = records(*nodes, journals=journals, repositories=repositories)
    return items.from_record(record)


APPROVED = review("alice", "APPROVED", "2026-12-01T09:10:00Z")


class RoundTest(unittest.TestCase):
    def test_a_review_by_a_person_is_an_item(self):
        item = one(node([APPROVED]))
        self.assertEqual(item.key, "acme/webapp#77")
        self.assertEqual(item.heading, "Approved")
        self.assertEqual(item.label, "approved #77")
        self.assertEqual(item.tone, "good")
        self.assertEqual(item.revision, items.timestamp("2026-12-01T09:10:00Z"))
        self.assertIsNone(item.answered_at)
        self.assertEqual(item.link, "https://github.com/acme/webapp/pull/77")
        self.assertEqual(item.confirm, ["claude-inbox", "screen", "github-feedback"])

    def test_bots_and_stans_own_replies_are_no_review(self):
        bot = review("claude", "COMMENTED", "2026-12-01T08:00:00Z", kind="Bot")
        reply = review("stan", "COMMENTED", "2026-12-01T08:30:00Z")
        self.assertEqual(records(node([bot, reply])), [])

    def test_the_round_is_every_reviewer_since_stans_last_reply_strongest_first(self):
        item = one(
            node(
                [
                    review("carol", "COMMENTED", "2026-12-01T07:00:00Z"),
                    review("stan", "COMMENTED", "2026-12-01T08:00:00Z"),
                    APPROVED,
                    review("bob", "COMMENTED", "2026-12-01T10:00:00Z"),
                    review("bob", "CHANGES_REQUESTED", "2026-12-01T10:01:00Z"),
                ]
            )
        )
        self.assertEqual((item.heading, item.tone), ("Changes requested", "bad"))
        self.assertEqual(item.answered_at, items.timestamp("2026-12-01T08:00:00Z"))
        self.assertEqual(item.revision, items.timestamp("2026-12-01T10:01:00Z"))
        self.assertEqual(
            [(found["login"], found["state"]) for found in item.details["reviews"]],
            [("bob", "CHANGES_REQUESTED"), ("alice", "APPROVED")],
        )
        self.assertEqual(
            item.session.prompt,
            "/finish sc-4242-faster-export #77 has received a request for changes from @bob and an approval from @alice",
        )
        self.assertEqual(item.summary, "acme/webapp#77 · @bob, @alice")

    def test_a_round_of_comments_alone_reads_as_commented(self):
        item = one(node([review("bob", "COMMENTED", "2026-12-01T10:00:00Z")]))
        self.assertEqual(
            (item.heading, item.label, item.tone),
            ("Commented", "commented #77", "mixed"),
        )

    def test_a_comment_of_stans_answers_the_round_too(self):
        comment = {"createdAt": "2026-12-01T11:00:00Z", "author": {"login": "stan"}}
        item = one(node([APPROVED], comments=[comment]))
        self.assertEqual(item.answered_at, items.timestamp("2026-12-01T11:00:00Z"))
        self.assertEqual(
            [found["login"] for found in item.details["reviews"]], ["alice"]
        )

    def test_a_reviewers_verdict_stands_over_their_later_comments(self):
        item = one(
            node(
                [
                    review("bob", "CHANGES_REQUESTED", "2026-12-01T10:00:00Z"),
                    review("bob", "COMMENTED", "2026-12-01T10:05:00Z"),
                    review("carol", "COMMENTED", "2026-12-01T10:06:00Z"),
                    review("dave", "CHANGES_REQUESTED", "2026-12-01T10:00:00Z"),
                    review("dave", "APPROVED", "2026-12-01T10:30:00Z"),
                ]
            )
        )
        self.assertEqual(item.heading, "Changes requested")
        self.assertEqual(
            [(found["login"], found["state"]) for found in item.details["reviews"]],
            [
                ("bob", "CHANGES_REQUESTED"),
                ("carol", "COMMENTED"),
                ("dave", "APPROVED"),
            ],
        )
        self.assertEqual(item.revision, items.timestamp("2026-12-01T10:30:00Z"))

    def test_a_deleted_account_reads_as_github_shows_it(self):
        gone = {
            "state": "APPROVED",
            "submittedAt": "2026-12-01T09:10:00Z",
            "author": None,
        }
        item = one(node([gone]))
        self.assertEqual(item.summary, "acme/webapp#77 · @ghost")
        self.assertTrue(item.session.prompt.endswith("an approval from @ghost"))

    def test_a_pending_review_does_not_count(self):
        self.assertEqual(records(node([review("alice", "PENDING", None)])), [])

    def test_search_terms(self):
        self.assertEqual(
            github_feedback.search_terms(["acme/webapp", "acme/tools"]),
            "is:pr is:open author:@me repo:acme/webapp repo:acme/tools",
        )


class JournalTest(unittest.TestCase):
    def test_the_storys_journal_by_the_branch(self):
        item = one(node([APPROVED]))
        self.assertEqual(item.details["journal"], "sc-4242-faster-export")
        self.assertEqual(item.details["found_by"], "the branch")
        self.assertEqual(item.session.name, "sc-4242+finish")
        self.assertEqual(item.problem, "")

    def test_a_chore_by_its_branch_and_a_fix_by_its_number(self):
        chore = one(node([APPROVED], head="chore/tidy-logs", title="Tidy the logs"))
        self.assertEqual(
            (chore.details["journal"], chore.session.name),
            ("chore-tidy-logs", "x-chore-tidy-logs+finish"),
        )
        fix = one(node([APPROVED], number=123, head="hotfix", title="Fix it"))
        self.assertEqual(
            (fix.details["journal"], fix.details["found_by"], fix.session.name),
            ("pr-123-hotfix", "the number", "x-pr-123-hotfix+finish"),
        )

    def test_a_journal_of_two_stories_and_another_of_one_is_two(self):
        item = one(
            node([APPROVED], head="sc-5151/split", title="[sc-5151] Split the imports")
        )
        self.assertEqual(
            item.problem, "2 journals match: sc-5150+5151, sc-5151-split-imports"
        )

    def test_a_journal_of_two_stories_by_either(self):
        item = one(node([APPROVED], head="sc-5150/start", title="[sc-5150] Start"))
        self.assertEqual(
            (item.details["journal"], item.session.name),
            ("sc-5150+5151", "sc-5150+finish"),
        )

    def test_the_description_only_when_nothing_else_names_one(self):
        named = one(
            node([APPROVED], head="misc", title="Misc", body="Follows sc-4242.")
        )
        self.assertEqual(
            (named.details["journal"], named.details["found_by"]),
            ("sc-4242-faster-export", "the description"),
        )
        ignored = one(node([APPROVED], body="Unlike sc-5151 and sc-5150."))
        self.assertEqual(ignored.details["journal"], "sc-4242-faster-export")

    def test_no_journal_is_a_problem_and_still_an_item(self):
        item = one(
            node([APPROVED], head="sc-9999/new", title="[sc-9999] New"), journals=[]
        )
        self.assertEqual(
            item.problem, "No journal for sc-9999, the branch sc-9999/new or pr-77"
        )
        self.assertEqual(item.session.name, "sc-9999+finish")

    def test_without_a_journal_the_entrys_other_prompt_offers_it(self):
        item = one(
            node([APPROVED], head="chore/misc", title="Misc"),
            journals=[],
            repositories=UNLINKED,
        )
        self.assertEqual(item.problem, "")
        self.assertEqual(item.session.name, "x-pr-77+finish")
        self.assertEqual(
            item.session.prompt,
            "/finish acme/webapp#77 has received an approval from @alice."
            " This work doesn't have a dedicated journal. Look for ongoing work that mentions it.",
        )
        self.assertEqual(item.details["journal"], "")

    def test_two_journals_stay_a_problem_with_the_other_prompt_too(self):
        item = one(
            node([APPROVED], head="sc-5151/split", title="[sc-5151] Split"),
            repositories=UNLINKED,
        )
        self.assertEqual(
            item.problem, "2 journals match: sc-5150+5151, sc-5151-split-imports"
        )


class ScreenTest(unittest.TestCase):
    def test_a_pull_request_without_a_journal_says_so(self):
        (record,) = records(
            node([APPROVED], head="chore/misc", title="Misc"),
            journals=[],
            repositories=UNLINKED,
        )
        request = {
            "item": record["details"]
            | {
                "title": record["title"],
                "heading": record["heading"],
                "key": record["key"],
            },
            "session": {
                "name": "x-pr-77+finish",
                "state": "new",
                "open": [],
                "prompt": record["session"]["prompt"],
            },
            "profiles": ["work"],
            "profile": "work",
        }
        canvas = github_feedback_screen.FeedbackScreen(request).paint(120, 30)
        rows = [canvas.text(y) for y in range(30)]
        self.assertTrue(
            any(
                "journal none · the session looks for work that mentions it" in row
                for row in rows
            ),
            rows,
        )

    def test_draws_the_round_the_journal_and_the_prompt(self):
        (record,) = records(
            node([APPROVED, review("bob", "CHANGES_REQUESTED", "2026-12-01T10:01:00Z")])
        )
        request = {
            "item": record["details"]
            | {
                "title": record["title"],
                "heading": record["heading"],
                "key": record["key"],
            },
            "session": {
                "name": "sc-4242/finish#3",
                "state": "new",
                "open": [
                    {
                        "name": "sc-4242/finish#2",
                        "status": "idle",
                        "active_at": "2026-12-01T08:05:00+00:00",
                    }
                ],
                "prompt": record["session"]["prompt"],
            },
            "profiles": ["work", "personal"],
            "profile": "work",
        }
        canvas = github_feedback_screen.FeedbackScreen(request).paint(120, 30)
        rows = [canvas.text(y) for y in range(30)]
        self.assertIn("Changes requested", rows[0])
        self.assertIn("acme/webapp #77", rows[2])
        self.assertIn("[sc-4242] Speed up the export", rows[3])
        self.assertIn("✗ @bob requested changes", rows[4])
        self.assertIn("✓ @alice approved", rows[5])
        self.assertIn("journal sc-4242-faster-export · from the branch", rows[6])
        self.assertIn("https://github.com/acme/webapp/pull/77", rows[7])
        self.assertIn(
            "/finish sc-4242-faster-export #77 has received a request for changes",
            rows[9],
        )
        self.assertTrue(rows[27].startswith("   └─ sc-4242/finish#3"))
        self.assertIn("⚠ sc-4242/finish#2 still open, idle since", rows[27])
        self.assertIn("start", rows[29])


if __name__ == "__main__":
    unittest.main()
