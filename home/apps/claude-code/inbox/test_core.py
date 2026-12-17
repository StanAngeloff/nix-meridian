import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import core
import items
import offers
import sessions

T = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)


def item(
    revision=T,
    answered=None,
    confirm=("screen",),
    title="Fix [sc-4242] things\nnow",
    output=None,
):
    return items.Item(
        key="acme/webapp#123",
        title=title,
        session=items.Session(
            "/srv/code/webapp",
            "x-review-pr-123",
            "/review acme/webapp#123",
            "work",
            output,
        ),
        revision=revision,
        answered_at=answered,
        heading="Review requested",
        summary="acme/webapp#123 · @alice",
        confirm=list(confirm) if confirm else None,
    )


def past(at: datetime) -> sessions.Session:
    return sessions.Session("old", "x-review-pr-123", False, at)


def round_item(revision=T) -> items.Item:
    """An item whose every offer starts a new session, sc-4242/finish then #2 and on."""
    return items.Item(
        key="acme/webapp#77",
        title="Speed up the export",
        session=items.Session("/srv/code/webapp", "sc-4242+finish", "/finish", "work"),
        revision=revision,
        heading="Approved",
        confirm=["screen"],
    )


class ShouldOfferTest(unittest.TestCase):
    def test_an_item_nothing_answered(self):
        self.assertTrue(core.should_offer(item(), None, [], False))

    def test_answered_by_an_offer_the_routine_or_a_session_after_it(self):
        later = T + timedelta(minutes=5)
        self.assertFalse(core.should_offer(item(), later, [], False))
        self.assertFalse(core.should_offer(item(answered=later), None, [], False))
        self.assertFalse(core.should_offer(item(), None, [past(later)], False))

    def test_a_revision_after_all_of_them_is_offered_again(self):
        earlier = T - timedelta(days=1)
        self.assertTrue(
            core.should_offer(item(answered=earlier), earlier, [past(earlier)], False)
        )

    def test_an_item_without_a_revision_is_offered_once(self):
        self.assertTrue(core.should_offer(item(revision=None), None, [], False))
        self.assertFalse(core.should_offer(item(revision=None), T, [], False))

    def test_never_while_a_session_runs_or_its_window_is_open(self):
        running = sessions.Session("id", "x-review-pr-123", True, T - timedelta(days=2))
        self.assertFalse(core.should_offer(item(), None, [running], False))
        self.assertFalse(core.should_offer(item(), None, [], True))

    def test_a_new_round_whatever_sessions_of_its_kind_did(self):
        idle = sessions.Session(
            "id", "sc-4242/finish#2", True, T - timedelta(hours=1), "idle"
        )
        self.assertTrue(core.should_offer(round_item(), None, [idle], True))
        # One busy when the news came may never have seen it, so it answers nothing; nor does a past one.
        busy = sessions.Session(
            "id", "sc-4242/finish#2", True, T + timedelta(minutes=1), "busy"
        )
        self.assertTrue(core.should_offer(round_item(), None, [busy], True))
        later = sessions.Session("old", "sc-4242/finish", False, T + timedelta(days=1))
        self.assertTrue(core.should_offer(round_item(), None, [later], False))
        # The routine's answer and the offer still do.
        self.assertFalse(
            core.should_offer(round_item(), T + timedelta(minutes=5), [], False)
        )

    def test_no_new_round_while_its_screen_still_shows(self):
        self.assertFalse(
            core.should_offer(round_item(), None, [], True, screen_open=True)
        )


class NamesTest(unittest.TestCase):
    def test_window_name_as_cc_names_it(self):
        self.assertEqual(
            core.window_name(item()), "webapp@x-review-pr-123[Fix (sc-4242) things now]"
        )
        self.assertEqual(core.window_name(item(title="  ")), "webapp@x-review-pr-123")

    def test_a_window_open_for_the_session(self):
        windows = [
            ("webapp@x-review-pr-1230[Other]", "/state/other.json"),
            ("-- Inbox --", ""),
            ("tools@x-something", ""),
        ]
        self.assertFalse(core.window_open(windows, "x-review-pr-123"))
        self.assertTrue(
            core.window_open(
                windows + [("webapp@x-review-pr-123[Fix]", "")], "x-review-pr-123"
            )
        )
        self.assertTrue(
            core.window_open([("webapp@x-review-pr-123#2", "")], "x-review-pr-123")
        )

    def test_a_screen_shows_one_offer_whatever_its_window_is_called(self):
        windows = [("webapp@sc-4242/finish[Speed up]", "/state/acme-webapp-77.json")]
        self.assertTrue(
            core.screen_showing(windows, Path("/state/acme-webapp-77.json"))
        )
        self.assertFalse(
            core.screen_showing(windows, Path("/state/acme-webapp-78.json"))
        )
        self.assertFalse(
            core.screen_showing(
                [("webapp@sc-4242/finish", "")], Path("/state/acme-webapp-77.json")
            )
        )

    def test_a_round_goes_by_the_name_of_its_kind(self):
        self.assertEqual(core.session_name(round_item()), "sc-4242/finish")
        self.assertEqual(
            core.window_name(round_item()), "webapp@sc-4242/finish[Speed up the export]"
        )


class SessionArgumentsTest(unittest.TestCase):
    def test_a_confirmed_item_starts_with_its_prompt(self):
        self.assertEqual(
            core.session_arguments(item(), "work", [], "uuid"),
            [
                "-P",
                "work",
                "-n",
                "x-review-pr-123",
                "--session-id",
                "uuid",
                "/review acme/webapp#123",
            ],
        )

    def test_an_item_started_at_once_asks_for_the_notification(self):
        arguments = core.session_arguments(
            item(confirm=None, output="/srv/out/report.md"), None, [], "uuid"
        )
        self.assertEqual(
            arguments[:4], ["-n", "x-review-pr-123", "--session-id", "uuid"]
        )
        self.assertTrue(
            arguments[4].startswith(
                "/review acme/webapp#123 When the work is done, run `claude-bubble-notify"
            )
        )
        self.assertIn("--open /srv/out/report.md", arguments[4])

    def test_an_effort_chosen_on_the_screen_goes_to_cc(self):
        self.assertEqual(
            core.session_arguments(item(), "work", [], "uuid", "medium")[:6],
            ["-P", "work", "--effort", "medium", "-n", "x-review-pr-123"],
        )
        self.assertEqual(
            core.session_arguments(item(), None, [past(T)], "uuid", "high"),
            ["--effort", "high", "-n", "x-review-pr-123", "-r", "old"],
        )

    def test_a_past_session_is_resumed_and_a_running_one_left_alone(self):
        self.assertEqual(
            core.session_arguments(item(), "work", [past(T)], "uuid"),
            ["-P", "work", "-n", "x-review-pr-123", "-r", "old"],
        )
        running = sessions.Session("live", "x-review-pr-123", True, T)
        self.assertIsNone(core.session_arguments(item(), "work", [running], "uuid"))

    def test_a_round_starts_a_new_session_under_its_name_as_it_is_whatever_runs(self):
        # cc's launcher numbers it as it starts, so two rounds started side by side never take the same number.
        found = [
            sessions.Session("a", "sc-4242/start", False, T),
            sessions.Session("b", "sc-4242/finish", False, T),
            sessions.Session("c", "sc-4242/finish#2", True, T),
        ]
        self.assertEqual(
            core.session_arguments(round_item(), "work", found, "uuid"),
            ["-P", "work", "-n", "sc-4242+finish", "--session-id", "uuid", "/finish"],
        )


def executable(path: Path, text: str) -> str:
    # The build's sandbox has no /usr/bin/env, so the stand-ins name bash by its path.
    path.write_text(f"#!{shutil.which('bash')}\n" + text)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


class PollAndOpenTest(unittest.TestCase):
    """A poll and an inbox window, with stand-ins for tmux, tmux-inbox, systemd-run and the routine."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        root = Path(self.directory.name)
        self.log = root / "log"
        self.log.mkdir()
        bin_path = root / "bin"
        bin_path.mkdir()
        executable(
            bin_path / "tmux-inbox",
            f'printf "%s\\n" "$@" > {self.log}/tmux-inbox; echo @9\n',
        )
        tmux = executable(
            bin_path / "tmux",
            f'printf "%s\\n" "$*" >> {self.log}/tmux; '
            'if [ "$1" = display ]; then printf "sock\\t%%9\\n"; fi; '
            f'if [ "$1" = list-panes ] && [ -e {self.log}/panes ]; then cat {self.log}/panes; fi\n',
        )
        systemd_run = executable(
            bin_path / "systemd-run", f'printf "%s\\n" "$@" > {self.log}/notification\n'
        )
        # Answers as cc does when asked which effort a session would start with, and never starts one.
        self.cc_effort = root / "cc-effort"
        self.cc_effort.write_text("xhigh\n")
        claude_cc = executable(
            bin_path / "claude-cc-stand-in",
            f'[ "$1" = --print-effort ] && [ -s {self.cc_effort} ] && cat {self.cc_effort} && exit 0; exit 1\n',
        )
        self.config = core.Config(
            command="/bin/claude-inbox",
            tools={
                "tmux": tmux,
                "systemd-run": systemd_run,
                "notification": "/bin/notification",
                "direnv": "/bin/direnv",
                "claude-cc": claude_cc,
            },
        )
        self.claude = root / "claude"
        self.items_file = root / "items"
        self.routine = [executable(bin_path / "routine", f"cat {self.items_file}\n")]
        claude = root / "claude"
        (claude / "sessions").mkdir(parents=True)
        (claude / "projects").mkdir()
        self.environment = mock.patch.dict(
            os.environ,
            {
                "PATH": f"{bin_path}:{os.environ['PATH']}",
                "XDG_STATE_HOME": str(root / "state"),
                "CLAUDE_CONFIG_DIR": str(claude),
            },
        )
        self.environment.start()
        os.environ.pop("TMUX_PANE", None)

    def tearDown(self):
        self.environment.stop()
        self.directory.cleanup()

    def routine_prints(self, *records: dict) -> None:
        self.items_file.write_text(
            "".join(json.dumps(record) + "\n" for record in records)
        )

    def record(self, **changes) -> dict:
        return {
            "key": "acme/webapp#123",
            "title": "Speed up the export",
            "revision": "2020-01-01T00:00:00Z",
            "heading": "Review requested",
            "summary": "acme/webapp#123 · @alice",
            "session": {
                "checkout": "/srv/code/webapp",
                "name": "x-review-pr-123",
                "prompt": "/review",
                "profile": "work",
            },
            "confirm": ["screen"],
        } | changes

    def offered_path(self) -> Path:
        return offers.path(core.offers_path("github-reviews"), "acme/webapp#123")

    def set_screen(self, script: str) -> None:
        screen = executable(Path(self.directory.name) / "bin" / "screen", script)
        raw = json.loads(self.offered_path().read_text())
        raw["item"]["confirm"] = [screen]
        self.offered_path().write_text(json.dumps(raw))

    def past_transcript(self, project: str, session_id: str) -> Path:
        folder = self.claude / "projects" / project
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{session_id}.jsonl"
        record = {"type": "custom-title", "customTitle": "x-review-pr-123"}
        path.write_text(json.dumps(record, separators=(",", ":")) + "\n")
        return path

    def test_a_request_again_finds_the_past_session_and_the_window_resumes_it(self):
        old = self.past_transcript("-srv-code-webapp--claude-worktrees-review", "old")
        a_while_ago = datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp()
        os.utime(old, (a_while_ago, a_while_ago))
        # The same name in another checkout's project is not this review.
        self.past_transcript("-srv-code-other", "elsewhere")
        self.routine_prints(self.record(revision="2099-01-01T00:00:00Z"))
        core.poll(self.config, "github-reviews", self.routine)
        offer = offers.load(self.offered_path())
        self.assertEqual([known["id"] for known in offer.sessions], ["old"])
        self.set_screen(
            'cat >/dev/null; echo \'{"decision": "start", "profile": "work"}\'\n'
        )
        with mock.patch.object(core, "start") as start:
            core.open_offer(self.config, self.offered_path())
        self.assertEqual(
            start.call_args.args[3],
            ["-P", "work", "-n", "x-review-pr-123", "-r", "old"],
        )

    def test_a_session_started_meanwhile_sends_the_screen_back_up(self):
        self.routine_prints(self.record())
        core.poll(self.config, "github-reviews", self.routine)
        record = {"sessionId": "live", "name": "x-review-pr-123", "status": "busy"}
        live = self.claude / "sessions" / f"{os.getpid()}.json"
        runs = Path(self.directory.name) / "runs"
        # The first screen decides to start while a session by the name starts elsewhere; the second is dismissed.
        self.set_screen(
            f"cat > {runs}.$(ls {runs}.* 2>/dev/null | wc -l)\n"
            f"if [ ! -e {live} ]; then echo '{json.dumps(record)}' > {live}; "
            'echo \'{"decision": "start"}\'; else echo \'{"decision": "dismiss"}\'; fi\n'
        )
        with mock.patch.object(core, "start") as start:
            core.open_offer(self.config, self.offered_path())
        start.assert_not_called()
        second = json.loads(Path(f"{runs}.1").read_text())
        self.assertEqual(second["session"]["state"], "running")

    def test_the_pane_loses_its_name_when_the_screen_cannot_start(self):
        self.routine_prints(self.record())
        core.poll(self.config, "github-reviews", self.routine)
        raw = json.loads(self.offered_path().read_text())
        raw["item"]["confirm"] = ["/nonexistent/screen"]
        self.offered_path().write_text(json.dumps(raw))
        with mock.patch.dict(os.environ, {"TMUX_PANE": "%7"}):
            with self.assertRaises(FileNotFoundError):
                core.open_offer(self.config, self.offered_path())
        calls = (self.log / "tmux").read_text().splitlines()
        self.assertEqual(
            calls[-4:],
            [
                "set -p -t %7 -u @inbox-item",
                "set -p -t %7 -u @inbox-icon",
                "set -p -t %7 -u @inbox-tone",
                "set -p -t %7 -u @inbox-offer",
            ],
        )

    def test_a_poll_offers_once_then_again_for_a_newer_revision(self):
        self.routine_prints(self.record())
        core.poll(self.config, "github-reviews", self.routine)
        offer = offers.read(core.offers_path("github-reviews"), "acme/webapp#123")
        self.assertEqual(offer.record["title"], "Speed up the export")
        window = (self.log / "tmux-inbox").read_text().splitlines()
        self.assertEqual(
            window[:5],
            [
                "add",
                "-n",
                "webapp@x-review-pr-123[Speed up the export]",
                "-c",
                "/srv/code/webapp",
            ],
        )
        self.assertEqual(
            window[5:], ["--", "/bin/claude-inbox", "open", str(offer.path)]
        )
        notification = (self.log / "notification").read_text().splitlines()
        self.assertEqual(
            notification[-5:],
            [
                "sock",
                "%9",
                "",
                "Speed up the export",
                "Review requested · acme/webapp#123 · @alice",
            ],
        )

        (self.log / "tmux-inbox").unlink()
        core.poll(self.config, "github-reviews", self.routine)
        self.assertFalse((self.log / "tmux-inbox").exists())

        self.routine_prints(self.record(revision="2099-01-01T00:00:00Z"))
        core.poll(self.config, "github-reviews", self.routine)
        self.assertTrue((self.log / "tmux-inbox").exists())
        self.assertIn("Review requested again", (self.log / "notification").read_text())

    def test_an_item_whose_window_fails_leaves_the_next_offered(self):
        bin_path = Path(self.directory.name) / "bin"
        executable(
            bin_path / "tmux-inbox",
            f'case "$*" in *x-review-pr-123*) echo cannot >&2; exit 1;; esac\n'
            f'printf "%s\\n" "$@" > {self.log}/tmux-inbox; echo @9\n',
        )
        other = self.record(key="acme/webapp#124")
        other["session"] = other["session"] | {"name": "x-review-pr-124"}
        self.routine_prints(self.record(), other)
        with self.assertRaises(SystemExit) as raised:
            core.poll(self.config, "github-reviews", self.routine)
        self.assertIn("acme/webapp#123", str(raised.exception))
        self.assertIsNone(
            offers.read(core.offers_path("github-reviews"), "acme/webapp#123")
        )
        self.assertIsNotNone(
            offers.read(core.offers_path("github-reviews"), "acme/webapp#124")
        )

    def test_a_failing_routine_ends_the_poll_in_one_line(self):
        failing = [
            executable(Path(self.directory.name) / "bin" / "failing", "exit 3\n")
        ]
        with self.assertRaises(SystemExit) as raised:
            core.poll(self.config, "github-reviews", failing)
        self.assertIn("exit 3", str(raised.exception))

    def round_record(self, **changes) -> dict:
        return (
            self.record(
                key="acme/webapp#77",
                heading="Approved",
                summary="acme/webapp#77 · @alice",
                link="https://github.com/acme/webapp/pull/77",
                session={
                    "checkout": "/srv/code/webapp",
                    "name": "sc-4242+finish",
                    "prompt": "/finish",
                    "profile": "work",
                },
            )
            | changes
        )

    def transcript(self, session_id: str, title: str) -> None:
        folder = self.claude / "projects" / "-srv-code-webapp"
        folder.mkdir(parents=True, exist_ok=True)
        record = {"type": "custom-title", "customTitle": title}
        (folder / f"{session_id}.jsonl").write_text(
            json.dumps(record, separators=(",", ":")) + "\n"
        )

    def test_a_problem_is_a_notification_once_then_the_item_once_it_has_gone(self):
        self.routine_prints(self.round_record(problem="No journal for sc-4242"))
        core.poll(self.config, "github-feedback", self.routine)
        self.assertFalse((self.log / "tmux-inbox").exists())
        notification = (self.log / "notification").read_text().splitlines()
        self.assertEqual(
            notification[-6:],
            [
                "",
                "",
                "https://github.com/acme/webapp/pull/77",
                "Speed up the export",
                "Approved · acme/webapp#77 · @alice",
                "No journal for sc-4242",
            ],
        )
        (self.log / "notification").unlink()
        core.poll(self.config, "github-feedback", self.routine)
        self.assertFalse((self.log / "notification").exists())
        self.routine_prints(self.round_record(problem="2 journals match: a, b"))
        core.poll(self.config, "github-feedback", self.routine)
        self.assertIn("2 journals match", (self.log / "notification").read_text())
        self.assertFalse((self.log / "tmux-inbox").exists())
        self.routine_prints(self.round_record())
        core.poll(self.config, "github-feedback", self.routine)
        window = (self.log / "tmux-inbox").read_text().splitlines()
        self.assertEqual(window[2], "webapp@sc-4242/finish[Speed up the export]")

    def test_a_round_starts_the_next_session_of_its_kind_beside_one_still_open(self):
        self.transcript("kick", "sc-4242/start")
        self.transcript("first", "sc-4242/finish")
        idle_since = datetime(2098, 12, 31, tzinfo=timezone.utc).timestamp() * 1000
        record = {
            "sessionId": "second",
            "name": "sc-4242/finish#2",
            "status": "idle",
            "statusUpdatedAt": idle_since,
        }
        (self.claude / "sessions" / f"{os.getpid()}.json").write_text(
            json.dumps(record)
        )
        # Newer than both earlier rounds, the open one idle since before it.
        self.routine_prints(self.round_record(revision="2099-01-01T00:00:00Z"))
        core.poll(self.config, "github-feedback", self.routine)
        offer_path = offers.path(core.offers_path("github-feedback"), "acme/webapp#77")
        # No keyword for sc-4242/finish, which cc would read as the story's own, sc-4242's.
        self.assertFalse((core.state_home() / "claude-cc" / "keywords").exists())
        notification = (self.log / "notification").read_text().splitlines()
        self.assertEqual(notification[-1], "Approved · acme/webapp#77 · @alice")
        screen_input = Path(self.directory.name) / "screen-input"
        raw = json.loads(offer_path.read_text())
        raw["item"]["confirm"] = [
            executable(
                Path(self.directory.name) / "bin" / "screen",
                f'cat > {screen_input}; echo \'{{"decision": "start"}}\'\n',
            )
        ]
        offer_path.write_text(json.dumps(raw))
        with mock.patch.object(core, "start") as start:
            core.open_offer(self.config, offer_path)
        session = json.loads(screen_input.read_text())["session"]
        self.assertEqual((session["name"], session["state"]), ("sc-4242+finish", "new"))
        self.assertEqual(
            [found["name"] for found in session["open"]], ["sc-4242/finish#2"]
        )
        arguments = start.call_args.args[3]
        self.assertEqual(
            arguments[:5], ["-P", "work", "-n", "sc-4242+finish", "--session-id"]
        )
        self.assertEqual(offers.load(offer_path).session_id, arguments[5])
        # cc numbers the round as it starts it; resuming the item goes back to that round, under that number.
        self.transcript(arguments[5], "sc-4242/finish#3")
        import main

        with mock.patch.object(core, "start") as start:
            main.resume(self.config, "github-feedback", None)
        self.assertEqual(
            start.call_args.args[3],
            ["-P", "work", "-n", "sc-4242/finish#3", "-r", arguments[5]],
        )

    def test_resuming_a_round_while_another_of_its_kind_runs(self):
        self.routine_prints(self.round_record())
        core.poll(self.config, "github-feedback", self.routine)
        offer_path = offers.path(core.offers_path("github-feedback"), "acme/webapp#77")
        offer = offers.load(offer_path)
        offers.write(offer.path, offer.record, offer.offered_at, "first", "work", [])
        self.transcript("first", "sc-4242/finish")
        record = {"sessionId": "second", "name": "sc-4242/finish#2", "status": "busy"}
        live = self.claude / "sessions" / f"{os.getpid()}.json"
        live.write_text(json.dumps(record))
        import main

        with mock.patch.object(core, "start") as start:
            main.resume(self.config, "github-feedback", None)
        self.assertEqual(
            start.call_args.args[3],
            ["-P", "work", "-n", "sc-4242/finish", "-r", "first"],
        )
        live.write_text(
            json.dumps(record | {"sessionId": "first", "name": "sc-4242/finish"})
        )
        with mock.patch.object(core, "start") as start, self.assertRaises(SystemExit):
            main.resume(self.config, "github-feedback", None)
        start.assert_not_called()

    def test_two_pull_requests_of_one_story_each_resume_their_own_round(self):
        self.routine_prints(
            self.round_record(),
            self.round_record(key="acme/webapp#78", summary="acme/webapp#78 · @bob"),
        )
        core.poll(self.config, "github-feedback", self.routine)
        for key, session_id, title in (
            ("acme/webapp#77", "first", "sc-4242/finish"),
            ("acme/webapp#78", "second", "sc-4242/finish#2"),
        ):
            offer = offers.read(core.offers_path("github-feedback"), key)
            offers.write(offer.path, offer.record, offer.offered_at, session_id)
            self.transcript(session_id, title)
        import main

        for key, expected in (
            ("acme/webapp#77", ["-P", "work", "-n", "sc-4242/finish", "-r", "first"]),
            (
                "acme/webapp#78",
                ["-P", "work", "-n", "sc-4242/finish#2", "-r", "second"],
            ),
        ):
            with mock.patch.object(core, "start") as start:
                main.resume(self.config, "github-feedback", key)
            self.assertEqual(start.call_args.args[3], expected)

    def test_a_round_whose_session_is_not_found_reopens_no_other(self):
        self.routine_prints(self.round_record())
        core.poll(self.config, "github-feedback", self.routine)
        offer = offers.read(core.offers_path("github-feedback"), "acme/webapp#77")
        offers.write(offer.path, offer.record, offer.offered_at, "never-started")
        self.transcript("other", "sc-4242/finish#2")
        import main

        with mock.patch.object(core, "start") as start, self.assertRaises(SystemExit):
            main.resume(self.config, "github-feedback", None)
        start.assert_not_called()

    def test_a_problem_a_poll_records_while_the_screen_shows_stays(self):
        self.routine_prints(self.round_record())
        core.poll(self.config, "github-feedback", self.routine)
        offer_path = offers.path(core.offers_path("github-feedback"), "acme/webapp#77")
        # The poll that runs while the screen shows finds a second journal.
        rewrite = (
            "import json, sys; path = sys.argv[1]; raw = json.load(open(path)); "
            "raw['problem'] = '2 journals match: a, b'; open(path, 'w').write(json.dumps(raw))"
        )
        raw = json.loads(offer_path.read_text())
        raw["item"]["confirm"] = [
            executable(
                Path(self.directory.name) / "bin" / "screen",
                f'cat >/dev/null; {sys.executable} -c "{rewrite}" {offer_path}; '
                'echo \'{"decision": "start"}\'\n',
            )
        ]
        offer_path.write_text(json.dumps(raw))
        with mock.patch.object(core, "start"):
            core.open_offer(self.config, offer_path)
        offer = offers.load(offer_path)
        self.assertEqual(
            (offer.problem, bool(offer.session_id)), ("2 journals match: a, b", True)
        )

    def test_the_warning_names_the_latest_round_still_open(self):
        found = [
            sessions.Session("a", "sc-4242/finish#2", True, T, "idle"),
            sessions.Session("b", "sc-4242/finish#3", True, T, "busy"),
            sessions.Session("c", "sc-4242#4", True, T, "busy"),
        ]
        session = core.screen_session(round_item(), found)
        self.assertEqual(session["name"], "sc-4242+finish")
        self.assertEqual(
            [found["name"] for found in session["open"]],
            ["sc-4242/finish#3", "sc-4242/finish#2"],
        )

    def test_no_second_round_while_the_first_still_shows_its_screen(self):
        self.routine_prints(self.round_record())
        offer_path = offers.path(core.offers_path("github-feedback"), "acme/webapp#77")
        (self.log / "panes").write_text(
            f"webapp@sc-4242/finish[Speed up the export]\t{offer_path}\n"
        )
        core.poll(self.config, "github-feedback", self.routine)
        self.assertFalse((self.log / "tmux-inbox").exists())
        (self.log / "panes").write_text(
            "webapp@sc-4242/finish[Speed up the export]\t\n"
        )
        core.poll(self.config, "github-feedback", self.routine)
        self.assertTrue((self.log / "tmux-inbox").exists())

    def test_another_pull_request_of_the_story_gets_a_window_beside_the_first_screen(
        self,
    ):
        # Both start sessions named sc-4242+finish, and the open screen is #76's, not #77's.
        self.routine_prints(self.round_record())
        other = offers.path(core.offers_path("github-feedback"), "acme/webapp#76")
        (self.log / "panes").write_text(
            f"webapp@sc-4242/finish[Speed up the export]\t{other}\n"
        )
        core.poll(self.config, "github-feedback", self.routine)
        self.assertTrue((self.log / "tmux-inbox").exists())

    def test_a_screen_marks_its_pane_with_the_offer_it_shows(self):
        offer_path = offers.path(core.offers_path("github-feedback"), "acme/webapp#77")
        with mock.patch.dict(os.environ, {"TMUX_PANE": "%7"}):
            core.mark_pane(
                self.config.tools["tmux"],
                items.from_record(self.round_record()),
                offer_path,
            )
            core.mark_pane(self.config.tools["tmux"], None)
        calls = (self.log / "tmux").read_text().splitlines()
        self.assertIn(f"set -p -t %7 @inbox-offer {offer_path}", calls)
        self.assertEqual(calls[-1], "set -p -t %7 -u @inbox-offer")

    def test_a_screen_marks_its_pane_with_the_tone_of_its_label(self):
        with mock.patch.dict(os.environ, {"TMUX_PANE": "%7"}):
            core.mark_pane(
                self.config.tools["tmux"],
                items.from_record(self.round_record(tone="good")),
            )
            core.mark_pane(self.config.tools["tmux"], None)
        calls = (self.log / "tmux").read_text().splitlines()
        self.assertIn("set -p -t %7 @inbox-tone good", calls)
        self.assertIn("set -p -t %7 -u @inbox-tone", calls)

    def test_a_screen_without_a_label_is_still_marked(self):
        with mock.patch.dict(os.environ, {"TMUX_PANE": "%7"}):
            core.mark_pane(self.config.tools["tmux"], items.from_record(self.record()))
        calls = (self.log / "tmux").read_text().splitlines()
        self.assertIn("set -p -t %7 @inbox-item acme/webapp#123", calls)

    def test_no_keyword_file_for_a_name_cc_cuts_to_nothing(self):
        core.save_keyword(
            items.from_record(
                self.record(
                    session={
                        "checkout": "/srv/code/webapp",
                        "name": "#odd",
                        "prompt": "p",
                    }
                )
            )
        )
        self.assertFalse((core.state_home() / "claude-cc" / "keywords").exists())

    def test_an_item_started_at_once_gets_no_arrival_notification(self):
        self.routine_prints(self.record(confirm=None))
        core.poll(self.config, "schedule-report", self.routine)
        self.assertTrue((self.log / "tmux-inbox").exists())
        self.assertFalse((self.log / "notification").exists())

    def test_the_window_runs_the_screen_then_starts_what_it_decided(self):
        self.routine_prints(self.record())
        core.poll(self.config, "github-reviews", self.routine)
        offer_path = offers.path(core.offers_path("github-reviews"), "acme/webapp#123")
        screen_input = Path(self.directory.name) / "screen-input"
        screen = executable(
            Path(self.directory.name) / "bin" / "screen",
            f'cat > {screen_input}; echo "drawn on the terminal" >&2; echo \'{{"decision": "start", "profile": "personal"}}\'\n',
        )
        record = json.loads(offer_path.read_text())
        record["item"]["confirm"] = [screen]
        offer_path.write_text(json.dumps(record))
        with mock.patch.object(core, "start") as start:
            core.open_offer(self.config, offer_path)
        checkout, output, arguments = start.call_args.args[1:]
        self.assertEqual(checkout, "/srv/code/webapp")
        self.assertEqual(arguments[:4], ["-P", "personal", "-n", "x-review-pr-123"])
        self.assertEqual(arguments[4], "--session-id")
        request = json.loads(screen_input.read_text())
        self.assertEqual(
            request["session"],
            {"name": "x-review-pr-123", "state": "none", "prompt": "/review"},
        )
        self.assertEqual(request["item"]["title"], "Speed up the export")
        self.assertEqual(offers.load(offer_path).session_id, arguments[5])
        self.assertEqual(offers.load(offer_path).profile, "personal")

    def test_the_screen_hears_ccs_effort_and_the_session_starts_at_the_chosen_one(self):
        self.routine_prints(self.record())
        core.poll(self.config, "github-reviews", self.routine)
        screen_input = Path(self.directory.name) / "screen-input"
        self.set_screen(
            f"cat > {screen_input}; "
            'echo \'{"decision": "start", "profile": "work", "effort": "medium"}\'\n'
        )
        with mock.patch.object(core, "start") as start:
            core.open_offer(self.config, self.offered_path())
        self.assertEqual(
            json.loads(screen_input.read_text())["effort"], {"default": "xhigh"}
        )
        self.assertEqual(
            start.call_args.args[3][:6],
            ["-P", "work", "--effort", "medium", "-n", "x-review-pr-123"],
        )

    def test_without_ccs_answer_the_screen_hears_no_effort(self):
        self.cc_effort.write_text("")
        self.routine_prints(self.record())
        core.poll(self.config, "github-reviews", self.routine)
        screen_input = Path(self.directory.name) / "screen-input"
        self.set_screen(f'cat > {screen_input}; echo \'{{"decision": "start"}}\'\n')
        with mock.patch.object(core, "start") as start:
            core.open_offer(self.config, self.offered_path())
        self.assertNotIn("effort", json.loads(screen_input.read_text()))
        self.assertNotIn("--effort", start.call_args.args[3])

    def test_a_dismissed_screen_starts_nothing_and_a_silent_one_fails(self):
        self.routine_prints(self.record())
        core.poll(self.config, "github-reviews", self.routine)
        offer_path = offers.path(core.offers_path("github-reviews"), "acme/webapp#123")
        record = json.loads(offer_path.read_text())
        for answer, outcome in (('{"decision": "dismiss"}', None), ("", SystemExit)):
            screen = executable(
                Path(self.directory.name) / "bin" / "screen",
                f"cat >/dev/null; echo '{answer}'\n",
            )
            record["item"]["confirm"] = [screen]
            offer_path.write_text(json.dumps(record))
            with mock.patch.object(core, "start") as start:
                if outcome:
                    with self.assertRaises(outcome):
                        core.open_offer(self.config, offer_path)
                else:
                    core.open_offer(self.config, offer_path)
            start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
