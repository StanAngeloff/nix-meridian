import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import names
import sessions

RG = shutil.which("rg") or "rg"
T = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)


def session(
    name: str, at: datetime = T, live: bool = False, id: str = ""
) -> sessions.Session:
    return sessions.Session(id or name, name, live, at)


class ParseTest(unittest.TestCase):
    def test_a_stage_or_none_after_the_plus(self):
        self.assertEqual(names.parse("sc-4242+finish"), names.Spec("sc-4242", "finish"))
        self.assertEqual(names.parse("sc-4242+"), names.Spec("sc-4242"))
        self.assertEqual(names.parse("sc-4242+finish").name, "sc-4242/finish")
        self.assertEqual(names.parse("sc-4242+").name, "sc-4242")

    def test_other_names_stand_for_themselves(self):
        for text in (
            "sc-4242",
            "sc-5150+5151",
            "+finish",
            "sc-4242++",
            "sc-4242+finish now",
            "sc-4242/finish#2",
        ):
            self.assertIsNone(names.parse(text), text)

    def test_the_last_plus_parts_a_base_that_has_one(self):
        self.assertEqual(
            names.parse("sc-5150+5151+finish"), names.Spec("sc-5150+5151", "finish")
        )


class NextNameTest(unittest.TestCase):
    def test_a_stage_starts_plain_then_counts_on(self):
        spec = names.parse("sc-4242+finish")
        self.assertEqual(names.next_name(spec, []), "sc-4242/finish")
        self.assertEqual(names.next_name(spec, ["sc-4242/finish"]), "sc-4242/finish#2")
        self.assertEqual(
            names.next_name(spec, ["sc-4242/finish", "sc-4242/finish#3", "sc-4242#7"]),
            "sc-4242/finish#4",
        )

    def test_no_stage_counts_the_storys_sessions_the_first_time(self):
        spec = names.parse("sc-4242+")
        self.assertEqual(names.next_name(spec, []), "sc-4242")
        self.assertEqual(names.next_name(spec, ["sc-4242/start"]), "sc-4242#2")
        self.assertEqual(
            names.next_name(spec, ["sc-4242/start", "sc-4242/start#2"]), "sc-4242#3"
        )
        self.assertEqual(
            names.next_name(spec, ["sc-4242/start", "sc-4242#2"]), "sc-4242#3"
        )

    def test_then_it_follows_its_own_numbers(self):
        spec = names.parse("sc-4242+")
        taken = ["sc-4242/start", "sc-4242#2", "sc-4242/finish", "sc-4242/finish#2"]
        self.assertEqual(names.next_name(spec, taken), "sc-4242#3")

    def test_names_the_scheme_never_gives_do_not_count(self):
        spec = names.parse("sc-4242+")
        self.assertEqual(
            names.next_name(
                spec, ["sc-42420", "sc-4242/start (Branch)", "sc-4242-notes"]
            ),
            "sc-4242",
        )


class ResumeTest(unittest.TestCase):
    def test_the_highest_number_then_the_one_active_last(self):
        spec = names.parse("sc-4242+finish")
        found = [
            session("sc-4242/finish", T + timedelta(days=3)),
            session("sc-4242/finish#2", T, id="older"),
            session("sc-4242/finish#2", T + timedelta(hours=1), id="newer"),
            session("sc-4242#5", T + timedelta(days=9)),
        ]
        self.assertEqual(names.to_resume(spec, found).id, "newer")
        self.assertIsNone(names.to_resume(names.parse("sc-4242+start"), found))


class CommandTest(unittest.TestCase):
    """claude-sessions as cc runs it, over transcripts in a stand-in Claude Code folder."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        root = Path(self.directory.name)
        self.claude = root / "claude"
        (self.claude / "sessions").mkdir(parents=True)
        self.project = self.claude / "projects" / "-srv-code-webapp"
        self.project.mkdir(parents=True)
        self.code = root / "code"
        self.code.mkdir()
        for module in ("main.py", "names.py", "sessions.py"):
            shutil.copy(Path(__file__).with_name(module), self.code)
        (self.code / "config.json").write_text(json.dumps({"tools": {"rg": RG}}))

    def tearDown(self):
        self.directory.cleanup()

    def transcript(self, session_id: str, title: str) -> None:
        record = {"type": "custom-title", "customTitle": title, "sessionId": session_id}
        (self.project / f"{session_id}.jsonl").write_text(
            json.dumps(record, separators=(",", ":")) + "\n"
        )

    def run_command(self, *arguments: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(self.code / "main.py"), *arguments],
            capture_output=True,
            text=True,
            env=os.environ | {"CLAUDE_CONFIG_DIR": str(self.claude)},
        )

    def test_next_and_resume(self):
        self.transcript("aaa", "sc-4242/start")
        self.transcript("bbb", "sc-4242#2")
        self.transcript("ccc", "sc-4242/finish")
        result = self.run_command("next", "sc-4242+", "/srv/code/webapp")
        self.assertEqual((result.returncode, result.stdout), (0, "sc-4242#3\n"))
        result = self.run_command("next", "sc-4242+finish", "/srv/code/webapp")
        self.assertEqual(result.stdout, "sc-4242/finish#2\n")
        result = self.run_command("resume", "sc-4242+", "/srv/code/webapp")
        self.assertEqual(result.stdout, "bbb\tsc-4242#2\n")

    def test_only_in_the_checkouts_projects(self):
        self.transcript("aaa", "sc-4242/start")
        result = self.run_command("next", "sc-4242+", "/srv/code/other")
        self.assertEqual(result.stdout, "sc-4242\n")

    def test_nothing_to_resume_or_still_running(self):
        result = self.run_command("resume", "sc-4242+finish", "/srv/code/webapp")
        self.assertEqual(result.returncode, 1)
        self.assertIn("no session sc-4242/finish to resume", result.stderr)
        record = {"sessionId": "live", "name": "sc-4242/finish", "status": "busy"}
        (self.claude / "sessions" / f"{os.getpid()}.json").write_text(
            json.dumps(record)
        )
        result = self.run_command("resume", "sc-4242+finish", "/srv/code/webapp")
        self.assertEqual(result.returncode, 1)
        self.assertIn("sc-4242/finish is still running", result.stderr)

    def test_a_name_without_such_a_plus_is_left_to_cc(self):
        result = self.run_command("next", "sc-5150+5151", "/srv/code/webapp")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (3, "", ""))


if __name__ == "__main__":
    unittest.main()
