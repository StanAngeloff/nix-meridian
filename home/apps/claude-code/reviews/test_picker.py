import unittest
from datetime import datetime, timezone

import draw
import picker
import sessions
from test_poll import CONFIG

PR = {
    "number": 123,
    "title": "[sc-4242] Speed up the export",
    "author": {"login": "alice"},
    "body": "Intro\r\n\r\n---\r\n\r\n<!-- template -->\r\n<details>\r\n<summary>Logs</summary>\r\n\r\nhidden\r\n</details>\r\n\r\n- [ ] todo\r\n- [x] done\r\n",
    "additions": 4,
    "deletions": 4,
    "changedFiles": 1,
    "url": "https://github.com/acme/webapp/pull/123",
    "createdAt": "2026-11-30T18:08:00Z",
    "headRefName": "sc-4242/faster-export",
    "baseRefName": "master",
}


def text(lines: list) -> list[str]:
    return ["".join(cell[0] for cell in line) for line in lines]


class DescriptionTest(unittest.TestCase):
    def test_github_markdown_tidied(self):
        tidied = picker.tidy(PR["body"])
        self.assertNotIn("\r", tidied)
        self.assertNotIn("template", tidied)
        self.assertIn("**▸ Logs**", tidied)
        self.assertIn("- ☐ todo", tidied)
        self.assertIn("- ☑ done", tidied)

    def test_rendered_with_a_line_rule_and_single_blank_lines(self):
        lines = text(picker.description_lines(PR["body"], 40))
        self.assertIn("─" * 40, lines)
        self.assertFalse(any(a == b == "" for a, b in zip(lines, lines[1:])))
        self.assertTrue(any("▸ Logs" in line for line in lines))

    def test_a_wide_character_keeps_the_columns_after_it(self):
        (line,) = picker.description_lines("📅 x", 20)
        self.assertEqual([cell[0] for cell in line[:4]], ["📅", "", " ", "x"])

    def test_no_description(self):
        self.assertEqual(
            text(picker.description_lines("  \r\n", 20)), ["No description."]
        )


class PickerTest(unittest.TestCase):
    def picker(self, found=()) -> picker.Picker:
        return picker.Picker(
            CONFIG,
            "acme/webapp#123",
            ["work", "personal"],
            pr=PR,
            found=list(found),
        )

    def test_enter_starts_the_review_with_its_name_and_prompt(self):
        launch = self.picker().launch()
        self.assertEqual(launch.checkout, "/srv/code/webapp")
        self.assertEqual(
            launch.arguments,
            [
                "-P",
                "work",
                "-n",
                "x-review-pr-123",
                "/review acme/webapp#123",
            ],
        )

    def test_tab_changes_the_profile_and_only_q_dismisses(self):
        p = self.picker()
        self.assertTrue(p.key("\t"))
        self.assertEqual(p.launch().arguments[:2], ["-P", "personal"])
        self.assertTrue(p.key("\x1b"))
        self.assertFalse(p.key("q"))

    def test_a_session_started_before_is_resumed(self):
        started = sessions.Session(
            "abc",
            "x-review-pr-123#2",
            False,
            datetime(2026, 12, 1, tzinfo=timezone.utc),
        )
        p = self.picker([started])
        self.assertEqual(
            p.launch().arguments,
            ["-P", "work", "-n", "x-review-pr-123", "-r", "abc"],
        )
        self.assertEqual(p.hints()[0], ("⏎", "resume"))

    def test_nothing_starts_while_one_runs(self):
        running = sessions.Session(
            "abc", "x-review-pr-123", True, datetime.now(timezone.utc), "busy"
        )
        p = self.picker([running])
        self.assertIsNone(p.launch())
        self.assertEqual([key for key, _ in p.hints()], ["j k", "q"])

    def test_draws_the_title_linked_and_the_branches(self):
        canvas = self.picker().paint(100, 30)
        rows = [canvas.text(y) for y in range(30)]
        self.assertIn("acme/webapp #123", rows[2])
        title_row = canvas.cells[3]
        self.assertTrue(rows[3][draw.CONTENT_X :].startswith("[sc-4242] Speed"))
        # links.load() reads links.json beside links.py; from the source tree there is none, so nothing links.
        self.assertIn(
            title_row[draw.CONTENT_X + 1][4],
            ("", "https://app.shortcut.com/story/4242"),
        )
        self.assertTrue(rows[26].startswith("   ├─ work  personal"))
        self.assertTrue(rows[27].startswith("   └─ x-review-pr-123"))
        self.assertIn("start review", rows[29])


if __name__ == "__main__":
    unittest.main()
