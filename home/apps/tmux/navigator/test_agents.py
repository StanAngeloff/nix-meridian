import json
import os
import tempfile
import time
from datetime import datetime, timezone
import unittest

import agents
from model import Branch, Pane, Session, Window

TICKS = os.sysconf("SC_CLK_TCK")
BOOT = 1000  # btime in the fake /proc/stat
STARTED = 2000.0  # when the fake Claude Code process started
BUSY_SINCE = 3000.0  # when its current turn began
NOW = 3100.0
LINGER = 30.0


def assistant(stop_reason, *tools):
    content = [
        {"type": "tool_use", "name": tool, "id": f"toolu_{tool}"} for tool in tools
    ]
    if not tools:
        content = [{"type": "text", "text": "done"}]
    return {
        "type": "assistant",
        "message": {"stop_reason": stop_reason, "content": content},
    }


def interruption(text="[Request interrupted by user for tool use]"):
    """The note Claude Code adds to an agent's transcript when the agent is stopped mid-turn."""
    return {
        "type": "user",
        "message": {"role": "user", "content": [{"type": "text", "text": text}]},
    }


class Fixture(unittest.TestCase):
    """A home with one Claude Code session, process 50 under the pane's shell 40, and a /proc to match."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.home = f"{self.temporary.name}/home"
        self.proc = f"{self.temporary.name}/proc"
        os.makedirs(self.proc)
        with open(f"{self.proc}/stat", "w") as handle:
            handle.write(f"cpu 1 2 3\nbtime {BOOT}\n")
        agents.BOOT_TIMES.clear()
        self.process("40", "zsh", ["50"], started=STARTED - 5)
        self.process("50", agents.CLAUDE_COMMAND, [], started=STARTED)
        self.directory = f"{self.home}/.claude/projects/-repo/S1"
        os.makedirs(f"{self.directory}/subagents")
        self.write(f"{self.directory}.jsonl", "", at=STARTED)
        self.record(status="busy")
        self.scanner = agents.Scanner(self.home, self.proc)

    def tearDown(self):
        self.temporary.cleanup()

    def write(self, path, text, at):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as handle:
            handle.write(text)
        os.utime(path, (at, at))

    def lines(self, path, entries, at):
        self.write(path, "".join(json.dumps(e) + "\n" for e in entries), at)

    def record(self, status, since=BUSY_SINCE):
        self.write(
            f"{self.home}/.claude/sessions/50.json",
            json.dumps(
                {
                    "sessionId": "S1",
                    "status": status,
                    "statusUpdatedAt": int(since * 1000),
                    "startedAt": int(STARTED * 1000),
                }
            ),
            at=since,
        )

    def process(self, pid, name, child_pids, started, command=None, output=None):
        directory = f"{self.proc}/{pid}"
        os.makedirs(f"{directory}/task/{pid}", exist_ok=True)
        os.makedirs(f"{directory}/fd", exist_ok=True)
        with open(f"{directory}/comm", "w") as handle:
            handle.write(name + "\n")
        with open(f"{directory}/task/{pid}/children", "w") as handle:
            handle.write(" ".join(child_pids) + (" " if child_pids else ""))
        ticks = int((started - BOOT) * TICKS)
        with open(f"{directory}/stat", "w") as handle:
            handle.write(f"{pid} ({name}) S" + " 0" * 18 + f" {ticks} 0 0\n")
        with open(f"{directory}/cmdline", "wb") as handle:
            handle.write("\0".join(command or [name]).encode() + b"\0")
        if output:
            os.symlink(output, f"{directory}/fd/1")

    def gone(self, pid):
        for parent in os.listdir(self.proc):
            children = f"{self.proc}/{parent}/task/{parent}/children"
            if os.path.exists(children):
                with open(children) as handle:
                    kept = [c for c in handle.read().split() if c != pid]
                with open(children, "w") as handle:
                    handle.write(" ".join(kept) + (" " if kept else ""))
        os.rename(f"{self.proc}/{pid}", f"{self.proc}/gone-{pid}")

    def agent(self, agent_id, meta, entries=(), at=BUSY_SINCE + 10):
        path = f"{self.directory}/subagents/agent-{agent_id}"
        self.write(path + ".meta.json", json.dumps(meta), at=at)
        self.lines(path + ".jsonl", entries, at=at)

    def scan(self, now=NOW, linger=LINGER, blocked_agents=frozenset(), state="working"):
        self.pane = Pane("%1", "claude", "~", "✳ task", state, pid="40")
        self.pane.blocked_agents = blocked_agents
        self.scanner.attach(
            [Session("default", [Window("@1", 1, "w", [self.pane])])], now, linger
        )
        return self.pane.branches


class SessionTest(Fixture):
    def test_a_pane_without_claude_code_or_a_session_file_has_no_branches(self):
        os.remove(f"{self.home}/.claude/sessions/50.json")
        self.agent("a1", {"description": "work", "requestShape": "background"})
        self.assertEqual(self.scan(), [])

    def test_a_session_in_the_bubbles_overlay_is_found_too(self):
        overlay = f"{self.temporary.name}/state/claude-cc/projects/b1/-other/S1"
        os.makedirs(os.path.dirname(overlay))
        os.rename(self.directory, overlay)
        os.rename(f"{self.directory}.jsonl", f"{overlay}.jsonl")
        self.directory = overlay
        self.scanner = agents.Scanner(
            self.home, self.proc, f"{self.temporary.name}/state"
        )
        self.agent("a1", {"description": "work", "requestShape": "background"})
        self.assertEqual([b.label for b in self.scan()], ["work"])

    def test_a_session_moved_into_a_worktrees_directory_is_followed_there(self):
        self.scanner = agents.Scanner(
            self.home, self.proc, f"{self.temporary.name}/state"
        )
        meta = {"description": "survey", "requestShape": "background", "spawnDepth": 1}
        self.agent("a1", meta)
        [branch] = self.scan()
        self.assertTrue(branch.running)
        # As EnterWorktree does: in a bubble, any project directory but the launch one is in its overlay.
        moved = f"{self.temporary.name}/state/claude-cc/projects/b1/-repo--claude-worktrees-w/S1"
        os.makedirs(os.path.dirname(moved))
        os.rename(self.directory, moved)
        os.rename(f"{self.directory}.jsonl", f"{moved}.jsonl")
        self.directory = moved
        self.agent("a1", meta | {"finished": True}, at=NOW)
        self.agent("a2", {"description": "review", "requestShape": "background"})
        branches = {b.label: b for b in self.scan(now=NOW + 1)}
        self.assertEqual(
            {label: b.running for label, b in branches.items()},
            {"review": True, "survey": False},
        )
        self.assertEqual(branches["survey"].ended_at, NOW)


class AgentTest(Fixture):
    def test_a_background_agent_runs_until_its_meta_says_finished_then_ticks_for_the_linger_time(
        self,
    ):
        meta = {"description": "survey", "requestShape": "background", "spawnDepth": 1}
        self.agent("a1", meta, [assistant("end_turn")])
        [branch] = self.scan()
        self.assertEqual(
            (branch.kind, branch.label, branch.running), ("agent", "survey", True)
        )
        self.write(
            f"{self.directory}/subagents/agent-a1.meta.json",
            json.dumps(meta | {"finished": True}),
            at=NOW,
        )
        [branch] = self.scan(now=NOW + 1)
        self.assertFalse(branch.running)
        self.assertFalse(branch.stopped)
        self.assertEqual(branch.ended_at, NOW)
        self.assertEqual(self.scan(now=NOW + LINGER + 1), [])

    def test_an_agent_claude_stops_shows_it_only_in_its_transcript_and_is_crossed_for_the_linger_time(
        self,
    ):
        meta = {"description": "wait", "requestShape": "background", "spawnDepth": 1}
        path = f"{self.directory}/subagents/agent-s1.jsonl"
        self.agent("s1", meta, [assistant("tool_use", "Bash")])
        self.assertTrue(self.scan()[0].running)
        self.lines(
            path,
            [assistant("tool_use", "Bash"), interruption(), {"type": "attachment"}],
            at=NOW,
        )
        [branch] = self.scan(now=NOW + 1)
        self.assertEqual(
            (branch.running, branch.stopped, branch.ended_at), (False, True, NOW)
        )
        self.assertEqual(self.scan(now=NOW + LINGER + 1), [])

    def test_stans_x_marks_the_meta_or_a_file_beside_it(self):
        meta = {"description": "x", "requestShape": "background"}
        self.agent("x1", meta | {"stoppedByUser": True}, at=NOW - 2)
        self.agent("x2", meta, at=NOW - 2)
        self.write(
            f"{self.directory}/subagents/agent-x2.stopped-by-user", "", at=NOW - 2
        )
        self.assertEqual(
            [(b.running, b.stopped) for b in self.scan()], [(False, True)] * 2
        )

    def test_a_stopped_agent_sent_a_message_runs_again(self):
        meta = {"description": "wait", "requestShape": "background"}
        path = f"{self.directory}/subagents/agent-r1.jsonl"
        stopped = [assistant("tool_use", "Bash"), interruption()]
        self.agent("r1", meta, stopped, at=NOW - 2)
        self.assertTrue(self.scan()[0].stopped)
        # Only the transcript changes: Claude Code replaced the meta, unchanged, a few seconds earlier.
        message = {
            "type": "user",
            "isMeta": True,
            "message": {"role": "user", "content": "The coordinator sent a message"},
        }
        self.lines(path, stopped + [message], at=NOW)
        [branch] = self.scan(now=NOW + 1)
        self.assertEqual((branch.running, branch.stopped), (True, False))

    def test_a_foreground_agent_stopped_mid_turn_is_crossed(self):
        self.agent(
            "f2",
            {"description": "explore"},
            [
                assistant("tool_use", "Read"),
                interruption("[Request interrupted by user]"),
            ],
            at=NOW - 5,
        )
        [branch] = self.scan()
        self.assertEqual((branch.running, branch.stopped), (False, True))

    def test_a_fork_is_called_by_its_name(self):
        self.agent(
            "f1",
            {
                "name": "fix-ctrl-g",
                "description": "prefix Ctrl+G does…",
                "requestShape": "background",
            },
        )
        self.assertEqual(self.scan()[0].label, "fix-ctrl-g")

    def test_a_foreground_agent_runs_until_its_transcript_ends_its_turn(self):
        path = f"{self.directory}/subagents/agent-a2.jsonl"
        self.agent("a2", {"description": "explore"}, [assistant("tool_use", "Read")])
        self.assertTrue(self.scan()[0].running)
        self.lines(path, [assistant("tool_use", "Read"), assistant("end_turn")], at=NOW)
        self.assertFalse(self.scan(now=NOW + 1)[0].running)

    def test_a_workflow_agents_structured_output_ends_its_turn(self):
        self.assertTrue(
            agents.turn_ended([json.dumps(assistant("tool_use", "StructuredOutput"))])
        )
        self.assertFalse(agents.turn_ended([json.dumps(assistant("tool_use", "Bash"))]))
        self.assertFalse(agents.turn_ended(["not json", ""]))

    def test_a_foreground_agent_from_before_the_current_turn_is_over(self):
        self.agent(
            "a3",
            {"description": "old"},
            [assistant("tool_use", "Bash")],
            at=BUSY_SINCE - 60,
        )
        self.assertEqual(self.scan(), [])

    def test_a_foreground_agent_is_over_once_its_session_is_idle(self):
        self.agent(
            "a4",
            {"description": "cut short"},
            [assistant("tool_use", "Bash")],
            at=NOW - 5,
        )
        self.assertTrue(self.scan()[0].running)
        self.record(status="idle", since=NOW)
        self.assertFalse(self.scan(now=NOW + 1)[0].running)

    def test_agents_from_before_the_process_started_and_team_members_are_left_out(self):
        self.agent(
            "old",
            {"description": "resumed", "requestShape": "background"},
            at=STARTED - 100,
        )
        self.agent(
            "mate",
            {
                "description": "teammate",
                "taskKind": "in_process_teammate",
                "spawnDepth": 0,
            },
        )
        self.assertEqual(self.scan(), [])

    def test_a_half_written_meta_is_read_again_on_the_next_look(self):
        path = f"{self.directory}/subagents/agent-a5.meta.json"
        self.agent("a5", {"description": "x", "requestShape": "background"})
        self.write(path, '{"description": "hal', at=BUSY_SINCE + 10)
        self.assertEqual(self.scan(), [])
        self.write(
            path,
            json.dumps({"description": "whole", "requestShape": "background"}),
            at=BUSY_SINCE + 10,
        )
        self.assertEqual([b.label for b in self.scan(now=NOW + 1)], ["whole"])


class NestingTest(Fixture):
    def spawn(self, child, depth, parent, label):
        """An agent of the given depth whose spawning call sits in parent's transcript."""
        tool = f"toolu_{child}"
        self.agent(
            child,
            {
                "description": label,
                "spawnDepth": depth,
                "toolUseId": tool,
                "requestShape": "background",
            },
        )
        if parent:
            spawned = {
                "type": "assistant",
                "message": {
                    "stop_reason": "tool_use",
                    "content": [{"type": "tool_use", "id": tool, "name": "Agent"}],
                },
            }
            path = f"{self.directory}/subagents/agent-{parent}.jsonl"
            with open(path, "a") as handle:
                handle.write(json.dumps(spawned) + "\n")
            os.utime(path, (BUSY_SINCE + 10, BUSY_SINCE + 10))

    def test_nested_agents_hang_under_the_agent_that_spawned_them_down_to_three_levels(
        self,
    ):
        self.spawn("p1", 1, None, "research")
        self.spawn("c1", 2, "p1", "chromium")
        self.spawn("g1", 3, "c1", "nss")
        self.spawn("d1", 4, "g1", "too deep")
        [root] = self.scan()
        self.assertEqual(root.label, "research")
        [child] = root.children
        self.assertEqual(child.label, "chromium")
        [grandchild] = child.children
        self.assertEqual((grandchild.label, grandchild.children), ("nss", []))

    def test_only_the_agent_whose_prompt_waits_is_marked(self):
        self.spawn("p1", 1, None, "research")
        self.spawn("c1", 2, "p1", "chromium")
        self.spawn("p2", 1, None, "survey")
        research, survey = self.scan(blocked_agents=frozenset({"c1"}))
        [chromium] = research.children
        self.assertEqual(
            [(b.label, b.blocked) for b in (research, chromium, survey)],
            [("research", False), ("chromium", True), ("survey", False)],
        )
        research, survey = self.scan(now=NOW + 1)
        self.assertFalse(research.children[0].blocked)

    def test_a_meta_that_names_the_parent_agent_links_to_it_directly(self):
        self.agent(
            "p3", {"description": "lead", "spawnDepth": 1, "requestShape": "background"}
        )
        self.agent(
            "c3",
            {
                "description": "helper",
                "spawnDepth": 2,
                "parentAgentId": "p3",
                "requestShape": "background",
            },
        )
        [root] = self.scan()
        self.assertEqual([c.label for c in root.children], ["helper"])

    def test_an_agent_reads_as_running_while_an_agent_it_started_still_runs(self):
        self.agent(
            "p4",
            {
                "description": "lead",
                "spawnDepth": 1,
                "requestShape": "background",
                "finished": True,
            },
            at=NOW - 2,
        )
        self.agent(
            "c4",
            {
                "description": "helper",
                "spawnDepth": 2,
                "parentAgentId": "p4",
                "requestShape": "background",
            },
        )
        [root] = self.scan()
        self.assertTrue(root.running)
        self.assertTrue(root.children[0].running)

    def test_a_background_agent_that_finished_and_is_resumed_runs_again(self):
        meta = {"description": "lead", "requestShape": "background"}
        self.agent("p5", meta | {"finished": True}, at=NOW - 2)
        self.assertFalse(self.scan()[0].running)
        # Claude Code replaces the meta, which shows in its directory's listing.
        path = f"{self.directory}/subagents/agent-p5.meta.json"
        self.write(path + ".new", json.dumps(meta), at=NOW)
        os.replace(path + ".new", path)
        self.assertTrue(self.scan(now=NOW + 1)[0].running)

    def test_a_stopped_agent_keeps_its_cross_while_an_agent_it_started_runs(self):
        lead = {"description": "lead", "spawnDepth": 1, "requestShape": "background"}
        self.agent(
            "p6", lead, [assistant("tool_use", "Agent"), interruption()], at=NOW - 2
        )
        helper = {
            "description": "helper",
            "spawnDepth": 2,
            "parentAgentId": "p6",
            "requestShape": "background",
        }
        self.agent("c6", helper)
        [root] = self.scan()
        self.assertEqual(
            (root.running, root.stopped, root.children[0].running), (False, True, True)
        )
        # Long after its own stop it stays, the helper still running under it…
        [root] = self.scan(now=NOW + LINGER + 5)
        self.assertEqual([c.label for c in root.children], ["helper"])
        # …and goes the linger time after the helper ends.
        self.write(
            f"{self.directory}/subagents/agent-c6.meta.json",
            json.dumps(helper | {"finished": True}),
            at=NOW + 40,
        )
        self.assertEqual(len(self.scan(now=NOW + 41)), 1)
        self.assertEqual(self.scan(now=NOW + 40 + LINGER + 1), [])

    def test_an_agent_whose_parent_is_not_found_hangs_under_the_session(self):
        self.spawn("p2", 1, None, "research")
        self.spawn("o2", 2, None, "orphan")
        for look in range(agents.SPAWN_LOOKS):
            branches = self.scan(now=NOW + look)
        self.assertEqual(sorted(b.label for b in branches), ["orphan", "research"])


class WorkflowTest(Fixture):
    def setUp(self):
        super().setUp()
        self.run = f"{self.directory}/subagents/workflows/wf_1"
        self.write(
            f"{self.directory}/workflows/scripts/review-changes-wf_1.js",
            "",
            at=NOW - 20,
        )
        self.journal = [
            {"type": "launched"},
            {
                "type": "started",
                "agentId": "w1",
                "label": "review:bugs",
                "phase": "Review",
            },
            {
                "type": "started",
                "agentId": "w2",
                "label": "review:perf",
                "phase": "Review",
            },
            {"type": "result", "agentId": "w1", "result": "ok"},
        ]
        self.lines(f"{self.run}/journal.jsonl", self.journal, at=NOW - 10)

    def test_while_every_agent_still_runs_none_is_done_as_claude_codes_progress_line_says(
        self,
    ):
        self.lines(f"{self.run}/journal.jsonl", self.journal[:3], at=NOW - 10)
        [branch] = self.scan()
        self.assertEqual(branch.detail, "Review 0/2")

    def test_one_line_with_its_phase_and_done_out_of_started_agents(self):
        [branch] = self.scan()
        self.assertEqual(
            (branch.kind, branch.label, branch.running),
            ("workflow", "review-changes", True),
        )
        self.assertEqual(branch.detail, "Review 1/2")
        self.assertEqual(
            [(c.label, c.running) for c in branch.children],
            [("review:perf", True), ("review:bugs", False)],
        )

    def test_a_workflow_whose_agent_waits_is_marked_on_its_line_too(self):
        [branch] = self.scan(blocked_agents=frozenset({"w2"}))
        self.assertTrue(branch.blocked)
        self.assertEqual(
            [(c.label, c.blocked) for c in branch.children],
            [("review:perf", True), ("review:bugs", False)],
        )

    def test_the_run_ends_when_its_record_is_written(self):
        self.scan()
        self.write(f"{self.directory}/workflows/wf_1.json", "{}", at=NOW + 5)
        [branch] = self.scan(now=NOW + 6)
        self.assertEqual(
            (branch.running, branch.detail, branch.ended_at), (False, "", NOW + 5)
        )
        self.assertTrue(all(not child.running for child in branch.children))
        self.assertEqual(self.scan(now=NOW + 5 + LINGER + 1), [])

    def test_the_journal_is_read_only_where_it_grew(self):
        self.scan()
        self.lines(
            f"{self.run}/journal.jsonl",
            self.journal
            + [
                {
                    "type": "started",
                    "agentId": "w3",
                    "label": "verify",
                    "phase": "Verify",
                }
            ],
            at=NOW,
        )
        [branch] = self.scan(now=NOW + 1)
        self.assertEqual(branch.detail, "Verify 1/3")


class ShellTest(Fixture):
    def background_shell(self, task, started, command=("pnpm", "test")):
        output = f"/tmp/claude-1000/-repo/S1/tasks/{task}.output"
        self.process("60", "bash", ["61"], started=started, output=output)
        self.process(
            "61",
            os.path.basename(command[0]),
            [],
            started=started,
            command=list(command),
        )
        with open(f"{self.proc}/50/task/50/children", "w") as handle:
            handle.write("60 ")

    def test_a_shell_the_transcript_put_in_the_background_shows_its_command_then_ticks_when_it_exits(
        self,
    ):
        self.background_shell(
            "b1", started=NOW - 5, command=("/nix/store/x-pnpm/bin/pnpm", "test")
        )
        self.lines(
            f"{self.directory}.jsonl",
            [{"toolUseResult": {"backgroundTaskId": "b1"}}],
            at=NOW,
        )
        [branch] = self.scan()
        self.assertEqual(
            (branch.kind, branch.label, branch.running), ("shell", "$ pnpm test", True)
        )
        self.gone("60")
        [branch] = self.scan(now=NOW + 2)
        self.assertEqual((branch.running, branch.ended_at), (False, NOW + 2))

    def test_a_shell_that_replaced_itself_with_its_command_is_called_by_that_command(
        self,
    ):
        output = "/tmp/claude-1000/-repo/S1/tasks/b3.output"
        self.process(
            "62",
            "node",
            [],
            started=BUSY_SINCE - 100,
            command=["node", "server.js"],
            output=output,
        )
        with open(f"{self.proc}/50/task/50/children", "w") as handle:
            handle.write("62 ")
        self.assertEqual([b.label for b in self.scan()], ["$ node server.js"])

    def test_a_command_run_in_a_sandbox_is_called_by_the_command_inside_it(self):
        # Plannotator, as Claude Code starts it: a shell, bwrap's sandbox, then Plannotator itself.
        output = "/tmp/claude-1000/-repo/S1/tasks/b4.output"
        self.process("63", "bash", ["64"], started=BUSY_SINCE - 100, output=output)
        self.process(
            "64",
            "bwrap",
            ["65"],
            started=BUSY_SINCE - 100,
            command=[
                "/nix/store/x-bubblewrap/bin/bwrap",
                "--unshare-user",
                "--bind",
                "/",
                "/",
            ],
        )
        self.process(
            "65",
            "plannotator",
            ["66"],
            started=BUSY_SINCE - 100,
            command=[
                "/nix/store/x-plannotator/libexec/plannotator/plannotator",
                "annotate-last",
            ],
        )
        self.process("66", "plannotator-rev", [], started=BUSY_SINCE - 100)
        with open(f"{self.proc}/50/task/50/children", "w") as handle:
            handle.write("63 ")
        self.assertEqual(
            [b.label for b in self.scan()], ["$ plannotator annotate-last"]
        )

    def test_the_shell_of_the_current_foreground_call_is_not_drawn(self):
        self.background_shell("f1", started=NOW - 5)
        self.assertEqual(self.scan(), [])

    def test_a_shell_older_than_the_current_turn_or_alive_while_idle_was_backgrounded(
        self,
    ):
        self.background_shell("b2", started=BUSY_SINCE - 100)
        self.assertEqual([b.label for b in self.scan()], ["$ pnpm test"])


class TimerTest(Fixture):
    """NOW is 1970-01-01 00:51:40 UTC, a Thursday."""

    def setUp(self):
        super().setUp()
        self.zone = os.environ.get("TZ")
        os.environ["TZ"] = "UTC"
        time.tzset()

    def tearDown(self):
        if self.zone is None:
            del os.environ["TZ"]
        else:
            os.environ["TZ"] = self.zone
        time.tzset()
        super().tearDown()

    background_shell = ShellTest.background_shell

    def timer(self, *arguments):
        self.background_shell(
            "t1",
            started=BUSY_SINCE - 100,
            command=("/nix/store/x-coreutils/bin/sleep",) + arguments,
        )
        [branch] = self.scan()
        return branch

    def test_a_sleep_is_drawn_as_the_time_it_wakes_then_ticks_when_its_shell_exits(
        self,
    ):
        branch = self.timer("600")
        self.assertEqual(
            (branch.kind, branch.label, branch.running), ("timer", "00:58", True)
        )
        self.gone("60")
        [branch] = self.scan(now=NOW + 2)
        self.assertEqual(
            (branch.kind, branch.label, branch.running), ("timer", "00:58", False)
        )

    def test_a_sleep_its_shell_opens_with_says_when_it_wakes(self):
        branch = self.timer("600")
        self.assertEqual(
            (branch.wakes_at, branch.started_at),
            (BUSY_SINCE - 100 + 600, BUSY_SINCE - 100),
        )

    def test_a_sleep_a_script_reaches_later_shows_its_time_but_says_nothing_of_the_scripts_end(
        self,
    ):
        self.background_shell("t1", started=BUSY_SINCE - 100, command=("make", "build"))
        self.scan()
        self.gone("61")
        self.process("61", "sleep", [], started=BUSY_SINCE, command=["sleep", "60"])
        with open(f"{self.proc}/60/task/60/children", "w") as handle:
            handle.write("61 ")
        [branch] = self.scan()
        self.assertEqual(
            (branch.kind, branch.label, branch.wakes_at), ("timer", "00:51", 0.0)
        )

    def test_its_arguments_add_up_with_their_units_as_gnu_sleep_reads_them(self):
        # 2900 + 1 m + 1.5 h + 30 s = 8390, 02:19:50
        self.assertEqual(self.timer("1m", "1.5h", "30s").label, "02:19")

    def test_a_wake_on_another_day_names_the_day(self):
        self.assertEqual(self.timer("1d").label, "Fri 00:48")

    def test_a_sleep_that_never_ends_stays_a_shell(self):
        self.assertEqual(self.timer("infinity").label, "$ sleep infinity")

    def test_a_sleep_whose_arguments_cannot_be_read_stays_a_shell(self):
        self.assertEqual(self.timer("--help").label, "$ sleep --help")

    def test_a_shell_that_moves_on_from_its_sleep_shows_its_next_command(self):
        self.timer("60")
        self.gone("61")
        self.process("61", "gh", [], started=NOW, command=["gh", "run", "view"])
        with open(f"{self.proc}/60/task/60/children", "w") as handle:
            handle.write("61 ")
        [branch] = self.scan()
        self.assertEqual((branch.kind, branch.label), ("shell", "$ gh run view"))


def wrapped(command):
    """A shell's command line as Claude Code starts a Bash call, a ! command or a monitor (2.1.330)."""
    quoted = command.replace("'", "'\"'\"'")
    return [
        "/nix/store/x-bash/bin/bash",
        "-c",
        "source /home/u/.claude/shell-snapshots/snapshot-bash-1.sh 2>/dev/null || true"
        f" && eval '{quoted}' < /dev/null && pwd -P >| /tmp/claude-1a2b-cwd",
    ]


def monitor_call(command, description):
    return {
        "type": "assistant",
        "message": {
            "stop_reason": "tool_use",
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_m",
                    "name": "Monitor",
                    "input": {
                        "command": command,
                        "description": description,
                        "timeout_ms": 600000,
                    },
                }
            ],
        },
    }


class MonitorTest(Fixture):
    def children(self, *pids):
        with open(f"{self.proc}/50/task/50/children", "w") as handle:
            handle.write(" ".join(pids) + " ")

    def monitor(self, pid, command, output="socket:[80349167]"):
        self.process(
            pid, "bash", [], started=NOW - 5, command=wrapped(command), output=output
        )

    def calls(self, *entries):
        self.lines(f"{self.directory}.jsonl", entries, at=NOW)

    def test_a_monitor_shows_its_description_then_ticks_when_it_ends(self):
        self.monitor("70", "bash watch-master-jobs.sh 60")
        self.children("70")
        self.calls(monitor_call("bash watch-master-jobs.sh 60", "master jobs"))
        [branch] = self.scan()
        self.assertEqual(
            (branch.kind, branch.label, branch.running),
            ("monitor", "master jobs", True),
        )
        self.gone("70")
        [branch] = self.scan(now=NOW + 2)
        self.assertEqual((branch.running, branch.ended_at), (False, NOW + 2))
        self.assertEqual(self.scan(now=NOW + 2 + LINGER + 1), [])

    def test_a_command_with_quotes_and_lines_is_matched_as_claude_code_quotes_it(
        self,
    ):
        command = "tail -f log |\n  grep --line-buffered 'ERROR'"
        self.monitor("70", command)
        self.children("70")
        self.calls(monitor_call(command, "errors in log"))
        self.assertEqual([b.label for b in self.scan()], ["errors in log"])

    def test_a_server_or_a_shell_writing_to_a_task_file_is_never_a_monitor(self):
        # An MCP server writes to a socket too; a Bash call's or a ! command's shell writes to its task's file.
        self.process(
            "71",
            "node",
            [],
            started=STARTED,
            command=["node", "mcp-server.mjs"],
            output="socket:[1]",
        )
        self.monitor(
            "72",
            "tail -f /dev/null",
            output="/tmp/claude-1000/-repo/S1/tasks/b9.output",
        )
        self.children("71", "72")
        self.calls(monitor_call("tail -f /dev/null", "idle"))
        # The shell started within the current turn, so it is the foreground call's and not drawn either.
        self.assertEqual(self.scan(), [])

    def test_a_monitor_started_again_is_called_by_the_latest_description(self):
        self.calls(
            monitor_call("tail -f log", "first watch"),
            monitor_call("tail -f log", "second watch"),
        )
        self.monitor("70", "tail -f log")
        self.children("70")
        self.assertEqual([b.label for b in self.scan()], ["second watch"])


class RobustnessTest(Fixture):
    def test_garbage_everywhere_never_raises(self):
        self.write(f"{self.directory}/subagents/agent-x.meta.json", "[1, 2", at=NOW)
        self.write(
            f"{self.directory}/subagents/agent-y.meta.json", '"a string"', at=NOW
        )
        self.write(
            f"{self.directory}/subagents/workflows/wf_9/journal.jsonl",
            "{bad\n[]\n",
            at=NOW,
        )
        self.write(f"{self.home}/.claude/sessions/50.json", "null", at=NOW)
        self.assertEqual(self.scan(), [])

    def test_a_look_that_fails_keeps_the_last_branches(self):
        self.agent("a1", {"description": "work", "requestShape": "background"})
        self.assertEqual(len(self.scan()), 1)
        self.scanner.branches = lambda *arguments: 1 / 0
        self.assertEqual([b.label for b in self.scan()], ["work"])


class DeepSleepTest(unittest.TestCase):
    """In UTC, NOW is 00:51:40; 00:58:20 is 400 seconds later."""

    def setUp(self):
        self.zone = os.environ.get("TZ")
        os.environ["TZ"] = "UTC"
        time.tzset()

    def tearDown(self):
        if self.zone is None:
            del os.environ["TZ"]
        else:
            os.environ["TZ"] = self.zone
        time.tzset()

    def sleep(self, *branches, state="read", idle_for=600):
        return agents.deep_sleep(state, list(branches), NOW - idle_for, NOW)

    def timer(self, wakes_in, kind="timer", running=True):
        label = agents.clock(NOW + wakes_in, NOW)
        return Branch(kind, f"t{wakes_in}", label, running, wakes_at=NOW + wakes_in)

    def test_idle_read_and_only_timers_far_enough_away_sleeps_until_the_next(self):
        self.assertEqual(self.sleep(self.timer(400)), "00:58")
        self.assertEqual(
            self.sleep(self.timer(900), self.timer(400, "recurring"), self.timer(3000)),
            "00:58 +2",
        )

    def test_a_timer_that_ended_does_not_count(self):
        self.assertEqual(
            self.sleep(self.timer(400), self.timer(900, running=False)), "00:58"
        )

    def shell(self, running_for, kind="shell"):
        return Branch(
            kind, f"s{running_for}", "$ job", True, started_at=NOW - running_for
        )

    def test_a_shell_running_for_long_waits_and_counts_after_the_next_timer(self):
        self.assertEqual(self.sleep(self.timer(400), self.shell(600)), "00:58 +1")

    def test_a_sleep_within_a_longer_script_counts_as_its_shell_not_as_a_timer(self):
        # A loop's "sleep 60" would wake the pane every minute; its shell's age decides instead.
        self.assertEqual(
            self.sleep(self.timer(400), self.shell(600, kind="timer")), "00:58 +1"
        )

    def test_a_young_shell_or_only_long_running_shells_stay_awake(self):
        self.assertEqual(self.sleep(self.timer(400), self.shell(200)), "")
        self.assertEqual(self.sleep(self.shell(600)), "")

    def test_it_stays_awake_otherwise(self):
        self.assertEqual(self.sleep(), "")  # no timer
        self.assertEqual(self.sleep(self.timer(400), state="unread"), "")
        self.assertEqual(self.sleep(self.timer(400), state="blocked"), "")
        self.assertEqual(self.sleep(self.timer(400), idle_for=200), "")
        self.assertEqual(self.sleep(self.timer(400), idle_for=NOW), "")  # not idle
        self.assertEqual(self.sleep(self.timer(200), self.timer(900)), "")  # wakes soon
        self.assertEqual(
            self.sleep(self.timer(400), Branch("agent", "a1", "x", True)), ""
        )
        self.assertEqual(
            self.sleep(self.timer(400), Branch("monitor", "70", "x", True)), ""
        )
        self.assertEqual(
            self.sleep(self.timer(400), Branch("shell", "b1", "$ make", True)), ""
        )
        self.assertEqual(
            self.sleep(Branch("recurring", "r", "Every hour", True)), ""
        )  # next fire unknown


class AppendedTest(unittest.TestCase):
    def test_the_first_look_reads_the_whole_file_then_only_whole_new_lines(self):
        with tempfile.TemporaryDirectory() as directory:
            path = f"{directory}/log"
            with open(path, "w") as handle:
                handle.write("old line one\nold line two\n")
            reader = agents.Appended(path)
            self.assertEqual(reader.lines(), ["old line one", "old line two"])
            with open(path, "a") as handle:
                handle.write("new\nhal")
            self.assertEqual(reader.lines(), ["new"])
            with open(path, "a") as handle:
                handle.write("f\n")
            self.assertEqual(reader.lines(), ["half"])
            self.assertEqual(reader.lines(), [])

    def test_with_markers_only_the_lines_holding_one_are_kept_across_chunks(self):
        with tempfile.TemporaryDirectory() as directory:
            path = f"{directory}/log"
            filler = "x" * 1000 + "\n"
            with open(path, "w") as handle:
                handle.write(
                    "first keep\n" + filler * 3000 + "a long keep line\n" + filler
                )
            reader = agents.Appended(path, (b"keep",))
            self.assertEqual(reader.lines(), ["first keep", "a long keep line"])


class HoldsTest(unittest.TestCase):
    def test_a_needle_split_between_two_chunks_is_found(self):
        with tempfile.TemporaryDirectory() as directory:
            path = f"{directory}/log"
            with open(path, "wb") as handle:
                handle.write(b"x" * (agents.CHUNK_BYTES - 3) + b'"toolu_1"' + b"y" * 10)
            self.assertTrue(agents.holds(path, b'"toolu_1"'))
            self.assertFalse(agents.holds(path, b'"toolu_2"'))


def stamp(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat().replace("+00:00", "Z")


def cron_call(call_id, expression, at, recurring=False):
    return {
        "type": "assistant",
        "timestamp": stamp(at),
        "message": {
            "content": [
                {
                    "type": "tool_use",
                    "id": call_id,
                    "name": "CronCreate",
                    "input": {
                        "cron": expression,
                        "prompt": "check",
                        "recurring": recurring,
                    },
                }
            ]
        },
    }


def cron_result(call_id, job_id, fires_at, at, recurring=False, schedule=""):
    result = {
        "id": job_id,
        "humanSchedule": schedule,
        "recurring": recurring,
        "durable": False,
        "nextFireAt": fires_at * 1000,
    }
    if recurring:
        result["maxAgeMs"] = 30 * 24 * 60 * 60 * 1000
    return {
        "type": "user",
        "timestamp": stamp(at),
        "message": {"content": [{"type": "tool_result", "tool_use_id": call_id}]},
        "toolUseResult": result,
    }


def cron_fire(job_id, expression, at):
    return {
        "type": "system",
        "subtype": "scheduled_task_fire",
        "taskId": job_id,
        "cron": expression,
        "timestamp": stamp(at),
    }


def cron_delete(job_id, at):
    return {
        "type": "assistant",
        "timestamp": stamp(at),
        "message": {
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_d",
                    "name": "CronDelete",
                    "input": {"id": job_id},
                }
            ]
        },
    }


class CronTest(Fixture):
    """In UTC, NOW is 1970-01-01 00:51:40, a Thursday; the session started at 00:33:20."""

    def setUp(self):
        super().setUp()
        self.zone = os.environ.get("TZ")
        os.environ["TZ"] = "UTC"
        time.tzset()
        self.entries = []

    def tearDown(self):
        if self.zone is None:
            del os.environ["TZ"]
        else:
            os.environ["TZ"] = self.zone
        time.tzset()
        super().tearDown()

    def transcript(self, *entries, filler=0):
        self.entries += [{"type": "progress", "data": "x" * 1000}] * filler + list(
            entries
        )
        self.lines(f"{self.directory}.jsonl", self.entries, at=NOW)

    def shown(self, now=NOW):
        return [(b.kind, b.label, b.running, b.stopped) for b in self.scan(now=now)]

    def test_a_one_shot_job_is_a_timer_until_it_fires_then_ticks_for_the_linger_time(
        self,
    ):
        # Asked for 01:30, the scheduler fires it a minute early, as its result says, and it shows so.
        self.transcript(
            cron_call("toolu_1", "30 1 1 1 *", at=3000),
            cron_result("toolu_1", "j1", 5340, at=3001),
        )
        self.assertEqual(self.shown(), [("timer", "01:29", True, False)])
        self.transcript(cron_fire("j1", "30 1 1 1 *", at=5341))
        self.assertEqual(self.shown(now=5350), [("timer", "01:29", False, False)])
        self.assertEqual(self.shown(now=5341 + LINGER + 1), [])

    def test_a_recurring_job_shows_its_next_fire_moved_as_its_first_was(self):
        # Every 15 minutes from 00:50: the match is 01:00, the scheduler moved it to 01:02.
        self.transcript(
            cron_call("toolu_1", "*/15 * * * *", at=3000, recurring=True),
            cron_result(
                "toolu_1",
                "j1",
                3720,
                at=3001,
                recurring=True,
                schedule="Every 15 minutes",
            ),
        )
        self.assertEqual(self.shown(), [("recurring", "01:02", True, False)])
        [job] = self.scan()
        self.assertEqual(job.wakes_at, 3720)
        self.transcript(cron_fire("j1", "*/15 * * * *", at=3721))
        [job] = self.scan(now=3730)
        self.assertEqual((job.label, job.wakes_at), ("01:17", 4620))

    def test_a_first_fire_further_from_the_expression_than_the_scheduler_moves_one_is_not_taken_as_its_shift(
        self,
    ):
        # Read otherwise than Claude Code read it, the expression alone sets the fires after the first.
        self.transcript(
            cron_call("toolu_1", "0 * * * *", at=3000, recurring=True),
            cron_result("toolu_1", "j1", 3600 + 45 * 60, at=3001, recurring=True),
        )
        self.assertEqual(self.shown(), [("recurring", "01:45", True, False)])
        self.transcript(cron_fire("j1", "0 * * * *", at=3600 + 45 * 60))
        self.assertEqual(self.shown(now=6400), [("recurring", "02:00", True, False)])

    def test_a_recurring_job_whose_expression_cannot_be_read_shows_its_schedule_after_its_first_fire(
        self,
    ):
        self.transcript(
            cron_call("toolu_1", "@hourly", at=3000, recurring=True),
            cron_result(
                "toolu_1", "j1", 3600, at=3001, recurring=True, schedule="Every hour"
            ),
            cron_fire("j1", "@hourly", at=3601),
        )
        self.assertEqual(
            self.shown(now=3610), [("recurring", "Every hour", True, False)]
        )

    def test_a_cancelled_job_is_crossed(self):
        self.transcript(
            cron_call("toolu_1", "30 1 1 1 *", at=3000),
            cron_result("toolu_1", "j1", 5340, at=3001),
            cron_delete("j1", at=3090),
        )
        self.assertEqual(self.shown(), [("timer", "01:29", False, True)])

    def test_jobs_are_listed_soonest_first(self):
        self.transcript(
            cron_call("toolu_1", "0 2 1 1 *", at=3000),
            cron_result("toolu_1", "late", 7200, at=3001),
            cron_call("toolu_2", "0 1 1 1 *", at=3002),
            cron_result("toolu_2", "early", 3600, at=3003),
        )
        self.assertEqual([label for _, label, _, _ in self.shown()], ["01:00", "02:00"])

    def test_a_read_session_idle_for_long_with_only_a_distant_job_sleeps_deeply(self):
        self.record("idle", since=NOW - 600)
        self.transcript(
            cron_call("toolu_1", "30 1 1 1 *", at=3000),
            cron_result("toolu_1", "j1", 5340, at=3001),
        )
        self.scan(state="read")
        self.assertEqual(self.pane.asleep, "01:29")
        self.scan(state="unread")
        self.assertEqual(self.pane.asleep, "")
        self.record("busy", since=NOW - 10)
        self.scan(state="read")
        self.assertEqual(self.pane.asleep, "")
        # Idle while a background shell still runs, as Claude Code words it.
        self.record("shell", since=NOW - 900)
        self.scan(state="read")
        self.assertEqual(self.pane.asleep, "01:29")

    def test_jobs_from_an_earlier_claude_code_process_are_left_out(self):
        self.transcript(
            cron_call("toolu_1", "0 1 1 1 *", at=1900),
            cron_result("toolu_1", "j1", 3600, at=1901),
        )
        self.assertEqual(self.shown(), [])

    def test_a_job_made_long_before_the_navigator_first_looked_is_still_found(self):
        self.transcript(
            cron_call("toolu_1", "0 1 1 1 *", at=3000),
            cron_result("toolu_1", "j1", 3600, at=3001),
        )
        self.transcript(filler=5000)  # 5 MB of other lines since
        self.assertEqual(self.shown(), [("timer", "01:00", True, False)])


if __name__ == "__main__":
    unittest.main()
