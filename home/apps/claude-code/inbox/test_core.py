import json
import os
import shutil
import stat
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


class NamesTest(unittest.TestCase):
    def test_window_name_as_cc_names_it(self):
        self.assertEqual(
            core.window_name(item()), "webapp@x-review-pr-123[Fix (sc-4242) things now]"
        )
        self.assertEqual(core.window_name(item(title="  ")), "webapp@x-review-pr-123")

    def test_a_window_open_for_the_session(self):
        names = ["webapp@x-review-pr-1230[Other]", "-- Inbox --", "tools@x-something"]
        self.assertFalse(core.window_open(names, "x-review-pr-123"))
        self.assertTrue(
            core.window_open(names + ["webapp@x-review-pr-123[Fix]"], "x-review-pr-123")
        )
        self.assertTrue(
            core.window_open(["webapp@x-review-pr-123#2"], "x-review-pr-123")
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

    def test_a_past_session_is_resumed_and_a_running_one_left_alone(self):
        self.assertEqual(
            core.session_arguments(item(), "work", [past(T)], "uuid"),
            ["-P", "work", "-n", "x-review-pr-123", "-r", "old"],
        )
        running = sessions.Session("live", "x-review-pr-123", True, T)
        self.assertIsNone(core.session_arguments(item(), "work", [running], "uuid"))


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
            'if [ "$1" = display ]; then printf "sock\\t%%9\\n"; fi\n',
        )
        systemd_run = executable(
            bin_path / "systemd-run", f'printf "%s\\n" "$@" > {self.log}/notification\n'
        )
        self.config = core.Config(
            command="/bin/claude-inbox",
            tools={
                "tmux": tmux,
                "systemd-run": systemd_run,
                "notification": "/bin/notification",
                "rg": shutil.which("rg") or "rg",
                "direnv": "/bin/direnv",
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
        return offers.path(core.offers_path("reviews"), "acme/webapp#123")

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
        core.poll(self.config, "reviews", self.routine)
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
        core.poll(self.config, "reviews", self.routine)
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
        core.poll(self.config, "reviews", self.routine)
        raw = json.loads(self.offered_path().read_text())
        raw["item"]["confirm"] = ["/nonexistent/screen"]
        self.offered_path().write_text(json.dumps(raw))
        with mock.patch.dict(os.environ, {"TMUX_PANE": "%7"}):
            with self.assertRaises(FileNotFoundError):
                core.open_offer(self.config, self.offered_path())
        calls = (self.log / "tmux").read_text().splitlines()
        self.assertEqual(
            calls[-2:], ["set -p -t %7 -u @inbox-item", "set -p -t %7 -u @inbox-icon"]
        )

    def test_a_poll_offers_once_then_again_for_a_newer_revision(self):
        self.routine_prints(self.record())
        core.poll(self.config, "reviews", self.routine)
        offer = offers.read(core.offers_path("reviews"), "acme/webapp#123")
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
        core.poll(self.config, "reviews", self.routine)
        self.assertFalse((self.log / "tmux-inbox").exists())

        self.routine_prints(self.record(revision="2099-01-01T00:00:00Z"))
        core.poll(self.config, "reviews", self.routine)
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
            core.poll(self.config, "reviews", self.routine)
        self.assertIn("acme/webapp#123", str(raised.exception))
        self.assertIsNone(offers.read(core.offers_path("reviews"), "acme/webapp#123"))
        self.assertIsNotNone(
            offers.read(core.offers_path("reviews"), "acme/webapp#124")
        )

    def test_a_failing_routine_ends_the_poll_in_one_line(self):
        failing = [
            executable(Path(self.directory.name) / "bin" / "failing", "exit 3\n")
        ]
        with self.assertRaises(SystemExit) as raised:
            core.poll(self.config, "reviews", failing)
        self.assertIn("exit 3", str(raised.exception))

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
        core.poll(self.config, "reviews", self.routine)
        offer_path = offers.path(core.offers_path("reviews"), "acme/webapp#123")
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
            request["session"], {"name": "x-review-pr-123", "state": "none"}
        )
        self.assertEqual(request["item"]["title"], "Speed up the export")
        self.assertEqual(offers.load(offer_path).session_id, arguments[5])
        self.assertEqual(offers.load(offer_path).profile, "personal")

    def test_a_dismissed_screen_starts_nothing_and_a_silent_one_fails(self):
        self.routine_prints(self.record())
        core.poll(self.config, "reviews", self.routine)
        offer_path = offers.path(core.offers_path("reviews"), "acme/webapp#123")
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
