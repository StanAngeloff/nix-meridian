import unittest

import draw

import screen

BODY = "Intro\r\n\r\n---\r\n\r\n<!-- template -->\r\n<details>\r\n<summary>Logs</summary>\r\n\r\nhidden\r\n</details>\r\n\r\n- [ ] todo\r\n- [x] done\r\n"


def text(lines: list) -> list[str]:
    return ["".join(cell[0] for cell in line) for line in lines]


def request(
    state="none", profiles=("work", "personal"), profile="work", effort=None
) -> dict:
    session = {"name": "x-review-pr-123", "state": state}
    if state != "none":
        session |= {"status": "idle", "active_at": "2026-12-01T10:00:00+00:00"}
    found = {
        "item": {
            "key": "acme/webapp#123",
            "title": "Speed up the export",
            "heading": "Review requested",
        },
        "session": session,
        "profiles": list(profiles),
        "profile": profile,
    }
    if effort:
        found["effort"] = {"default": effort}
    return found


class MarkdownTest(unittest.TestCase):
    def test_github_markdown_tidied(self):
        tidied = screen.tidy(BODY)
        self.assertNotIn("\r", tidied)
        self.assertNotIn("template", tidied)
        self.assertIn("**▸ Logs**", tidied)
        self.assertIn("- ☐ todo", tidied)
        self.assertIn("- ☑ done", tidied)

    def test_rendered_with_a_line_rule_and_single_blank_lines(self):
        lines = text(screen.markdown_lines(BODY, 40))
        self.assertIn("─" * 40, lines)
        self.assertFalse(any(a == b == "" for a, b in zip(lines, lines[1:])))
        self.assertTrue(any("▸ Logs" in line for line in lines))

    def test_a_wide_character_keeps_the_columns_after_it(self):
        (line,) = screen.markdown_lines("📅 x", 20)
        self.assertEqual([cell[0] for cell in line[:4]], ["📅", "", " ", "x"])

    def test_nothing_to_render(self):
        self.assertEqual(text(screen.markdown_lines("  \r\n", 20)), ["No description."])


class KeysTest(unittest.TestCase):
    def test_enter_starts_with_the_profile_tab_chose(self):
        s = screen.Screen(request())
        self.assertIsNone(s.key("\t"))
        self.assertEqual(s.key("\r"), {"decision": "start", "profile": "personal"})

    def test_only_q_dismisses(self):
        s = screen.Screen(request())
        self.assertIsNone(s.key("\x1b"))
        self.assertEqual(s.key("q"), {"decision": "dismiss"})

    def test_nothing_starts_while_the_session_runs(self):
        s = screen.Screen(request(state="running"))
        self.assertIsNone(s.key("\r"))
        self.assertEqual([key for key, _ in s.hints()], ["j k", "q"])

    def test_a_past_session_is_resumed(self):
        s = screen.Screen(request(state="past"))
        self.assertEqual(s.hints()[0], ("⏎", "resume"))

    def test_a_new_session_starts_beside_one_of_its_kind_still_open(self):
        new = request()
        new["session"] = {
            "name": "sc-4242/finish#3",
            "state": "new",
            "open": [
                {
                    "name": "sc-4242/finish#2",
                    "status": "busy",
                    "active_at": "2026-12-01T10:00:00+00:00",
                },
                {
                    "name": "sc-4242/finish",
                    "status": "idle",
                    "active_at": "2026-12-01T09:00:00+00:00",
                },
            ],
        }
        s = screen.Screen(new)
        self.assertEqual(s.hints()[0], ("⏎", "start"))
        self.assertEqual(s.key("\r"), {"decision": "start", "profile": "work"})
        rows = [s.paint(100, 20).text(y) for y in range(20)]
        self.assertIn(
            "sc-4242/finish#3  ⚠ sc-4242/finish#2 and 1 more still open, busy", rows[17]
        )

    def test_the_title_is_rounded_off_in_grey_on_the_border(self):
        row = screen.Screen(request(state="past")).paint(100, 20).cells[0]
        heading = row[3 : 3 + len("Review requested")]
        self.assertEqual(
            {(cell[1], cell[2]) for cell in heading},
            {(draw.SESSION_FG, draw.SESSION_BG)},
        )
        self.assertEqual(
            (row[0][1], row[2][1], row[-1][1]),
            (draw.BORDER, draw.SESSION_BG, draw.BORDER),
        )

    def test_the_frame_draws_the_title_and_the_branches(self):
        canvas = screen.Screen(request(state="past")).paint(100, 20)
        rows = [canvas.text(y) for y in range(20)]
        # The heading rounded off on the border, where tmux draws a pane's title.
        self.assertTrue(rows[0].startswith("──\ue0b6Review requested\ue0b4─"))
        self.assertTrue(rows[3][5:].startswith("Speed up the export"))
        self.assertTrue(rows[16].startswith("   ├─ work  personal"))
        self.assertTrue(rows[17].startswith("   └─ x-review-pr-123"))
        self.assertIn("started before, last active", rows[17])


if __name__ == "__main__":
    unittest.main()


class EffortTest(unittest.TestCase):
    def test_the_row_starts_on_the_level_cc_would_take_and_arrows_move_along_it(self):
        s = screen.Screen(request(effort="xhigh"))
        self.assertIn(("← →", "effort"), s.hints())
        rows = [s.paint(100, 20).text(y) for y in range(20)]
        self.assertIn("├─ low  medium  high  xhigh  max", rows[16])
        self.assertNotIn("by default", rows[16])
        for key in ("\x1b[D", "h"):
            s.key(key)
        rows = [s.paint(100, 20).text(y) for y in range(20)]
        self.assertIn("xhigh by default", rows[16])
        self.assertEqual(
            s.key("\r"), {"decision": "start", "profile": "work", "effort": "medium"}
        )

    def test_the_ends_hold_and_the_default_level_passes_nothing(self):
        s = screen.Screen(request(effort="max"))
        for key in ("\x1b[C", "l", "l"):
            s.key(key)
        self.assertEqual(s.key("\r"), {"decision": "start", "profile": "work"})
        for _ in range(9):
            s.key("\x1b[D")
        self.assertEqual(
            s.key("\r"), {"decision": "start", "profile": "work", "effort": "low"}
        )

    def test_without_cc_s_answer_there_is_no_row_and_no_effort(self):
        s = screen.Screen(request())
        self.assertNotIn(("← →", "effort"), s.hints())
        rows = [s.paint(100, 20).text(y) for y in range(20)]
        self.assertFalse(any("xhigh" in row for row in rows))
        s.key("\x1b[D")
        self.assertEqual(s.key("\r"), {"decision": "start", "profile": "work"})
