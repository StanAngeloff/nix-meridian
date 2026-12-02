import json
import os
import tempfile
import unittest
from pathlib import Path

import sessions


class SameNameTest(unittest.TestCase):
    def test_suffixes_cc_cuts_count_others_do_not(self):
        self.assertTrue(sessions.same_name("x-review-pr-123", "x-review-pr-123"))
        self.assertTrue(sessions.same_name("x-review-pr-123#2", "x-review-pr-123"))
        self.assertTrue(
            sessions.same_name("x-review-pr-123/round 2", "x-review-pr-123")
        )
        self.assertFalse(sessions.same_name("x-review-pr-1230", "x-review-pr-123"))
        self.assertFalse(sessions.same_name("x-review-pr-123-again", "x-review-pr-123"))
        self.assertFalse(sessions.same_name("", "x-review-pr-123"))


class FindTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.claude = Path(self.directory.name)
        (self.claude / "sessions").mkdir()
        self.project = self.claude / "projects" / "-srv-code-webapp"
        self.project.mkdir(parents=True)

    def tearDown(self):
        self.directory.cleanup()

    def transcript(
        self, session_id: str, *titles: str, project: Path | None = None
    ) -> Path:
        path = (project or self.project) / f"{session_id}.jsonl"
        lines = [
            json.dumps(
                {"type": "user", "message": {"content": f"mentions {titles[0]}"}}
            )
        ]
        lines += [
            json.dumps(
                {"type": "custom-title", "customTitle": title, "sessionId": session_id},
                separators=(",", ":"),
            )
            for title in titles
        ]
        path.write_text("\n".join(lines) + "\n")
        return path

    def test_a_past_session_by_its_last_name(self):
        self.transcript("aaa", "x-review-pr-123")
        self.transcript("bbb", "x-review-pr-123", "renamed later")
        self.transcript("cdc", "x-review-pr-1230")
        found = sessions.find(self.claude, "x-review-pr-123")
        self.assertEqual([session.id for session in found], ["aaa"])
        self.assertFalse(found[0].live)

    def test_a_worktree_project_counts(self):
        worktree = (
            self.claude / "projects" / "-srv-code-webapp--claude-worktrees-review"
        )
        worktree.mkdir()
        self.transcript("ddd", "x-review-pr-123#2", project=worktree)
        self.assertEqual(
            [s.id for s in sessions.find(self.claude, "x-review-pr-123")], ["ddd"]
        )

    def test_a_sub_agent_transcript_does_not(self):
        nested = self.project / "eee" / "subagents"
        nested.mkdir(parents=True)
        self.transcript("agent-1", "x-review-pr-123", project=nested)
        self.assertEqual(sessions.find(self.claude, "x-review-pr-123"), [])

    def test_a_running_session_comes_first_and_once(self):
        self.transcript("fff", "x-review-pr-123")
        record = {"sessionId": "fff", "name": "x-review-pr-123", "status": "idle"}
        (self.claude / "sessions" / f"{os.getpid()}.json").write_text(
            json.dumps(record)
        )
        found = sessions.find(self.claude, "x-review-pr-123")
        self.assertEqual(
            [(s.id, s.live, s.status) for s in found], [("fff", True, "idle")]
        )
        self.assertEqual(sessions.latest(found).id, "fff")

    def test_a_running_session_was_last_active_when_it_stopped_working(self):
        stopped = 1_796_000_000_000
        for status, expected in (
            ("idle", stopped / 1000),
            ("busy", None),
            ("shell", None),
        ):
            record = {
                "sessionId": "fff",
                "name": "x-review-pr-123",
                "status": status,
                "statusUpdatedAt": stopped,
            }
            (self.claude / "sessions" / f"{os.getpid()}.json").write_text(
                json.dumps(record)
            )
            (found,) = sessions.live_sessions(self.claude, "x-review-pr-123")
            if expected:
                self.assertEqual(found.active_at.timestamp(), expected)
            else:
                self.assertGreater(found.active_at.timestamp(), stopped / 1000)

    def test_a_session_file_whose_process_has_gone_does_not_count(self):
        record = {"sessionId": "ggg", "name": "x-review-pr-123"}
        (self.claude / "sessions" / "999999999.json").write_text(json.dumps(record))
        self.assertEqual(sessions.find(self.claude, "x-review-pr-123"), [])

    def test_narrowed_to_a_checkouts_projects_and_to_recent_transcripts(self):
        other = self.claude / "projects" / "-srv-code-other"
        other.mkdir()
        self.transcript("mine", "x-review-pr-123")
        self.transcript("theirs", "x-review-pr-123", project=other)
        prefix = sessions.project_prefix("/srv/code/webapp/")
        self.assertEqual(prefix, "-srv-code-webapp")
        narrowed = sessions.find(self.claude, "x-review-pr-123", prefix=prefix)
        self.assertEqual([s.id for s in narrowed], ["mine"])
        later = sessions.find(self.claude, "x-review-pr-123", since=4_000_000_000)
        self.assertEqual(later, [])

    def test_only_the_transcripts_end_is_read_for_its_name(self):
        path = self.project / "jjj.jsonl"
        title = {"type": "custom-title", "customTitle": "x-review-pr-123"}
        filler = json.dumps({"type": "user", "message": {"content": "x" * 1000}})
        later = [json.dumps(title, separators=(",", ":"))] + [filler] * 20
        # A name given long ago, then renamed: only the last record near the end counts.
        path.write_text(
            "\n".join(
                [json.dumps(title | {"customTitle": "old-name"})]
                + [filler] * 400
                + later
            )
            + "\n"
        )
        self.assertGreater(path.stat().st_size, sessions.TAIL)
        self.assertEqual(sessions.transcript_name(path), "x-review-pr-123")
        self.assertEqual(
            [s.id for s in sessions.find(self.claude, "x-review-pr-123")], ["jjj"]
        )
        self.assertEqual(sessions.find(self.claude, "old-name"), [])

    def test_latest_is_the_one_active_last(self):
        old = self.transcript("hhh", "x-review-pr-123")
        os.utime(old, (1_000_000_000, 1_000_000_000))
        self.transcript("iii", "x-review-pr-123#2")
        self.assertEqual(
            sessions.latest(sessions.find(self.claude, "x-review-pr-123")).id,
            "iii",
        )
        self.assertIsNone(sessions.latest([]))


if __name__ == "__main__":
    unittest.main()
