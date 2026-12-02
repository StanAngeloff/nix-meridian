"""Behavior tests for which sessions drive the tmux traffic light.

claude-tmux-state.sh runs from every Claude Code hook, including the hooks of a headless session started inside an interactive one.
That headless session inherits TMUX_PANE or the bubble event channel, so it must stay silent, or its SessionEnd clears the parent's light.
The script runs from source along the bubble path, appending to an event file under tmp_path.
How a blocked pane is held and released runs against a private tmux server with home/apps/tmux/claude-state.conf sourced,
never the user's own.
Run after changing the script, from the repository root:

    nix shell --inputs-from "path:$PWD" nixpkgs#python3Packages.pytest \
      --command pytest -p no:cacheprovider tests/claude-code/test_tmux_state.py
"""

import json
import os
import pathlib
import shutil
import subprocess
import tempfile

import pytest

STATE_FILE = (
    pathlib.Path(__file__).resolve().parents[2]
    / "home"
    / "apps"
    / "claude-code"
    / "hooks"
    / "claude-tmux-state.sh"
)
STATE_CONF = (
    pathlib.Path(__file__).resolve().parents[2]
    / "home"
    / "apps"
    / "tmux"
    / "claude-state.conf"
)

# One payload per event that resolves to an action, with the action an interactive session gets.
PAYLOADS = [
    ({"hook_event_name": "SessionStart", "source": "startup"}, "session-start"),
    ({"hook_event_name": "UserPromptSubmit", "prompt": "ok"}, "turn-start"),
    ({"hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion"}, "blocked"),
    ({"hook_event_name": "PermissionRequest", "tool_name": "Bash"}, "blocked"),
    ({"hook_event_name": "Stop"}, "turn-end"),
    ({"hook_event_name": "SessionEnd", "reason": "other"}, "session-end"),
]
PAYLOAD_IDS = [payload["hook_event_name"] for payload, _ in PAYLOADS]

# Claude Code reports a terminal session as "cli"; unset reads the same way.
INTERACTIVE_ENTRYPOINTS = ["cli", None]
# `claude -p` turns an inherited "cli" into "sdk-cli"; the Agent SDK sets "sdk-ts" or "sdk-py".
HEADLESS_ENTRYPOINTS = ["sdk-cli", "sdk-ts", "sdk-py"]


def run_hook(tmp_path, payload, entrypoint):
    event_file = tmp_path / "events"
    environment = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "CLAUDE_BUBBLE_EVENT_FILE": str(event_file),
    }
    if entrypoint is not None:
        environment["CLAUDE_CODE_ENTRYPOINT"] = entrypoint
    result = subprocess.run(
        ["bash", str(STATE_FILE)],
        input=json.dumps({"session_id": "test", **payload}),
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return event_file.read_text() if event_file.exists() else ""


@pytest.mark.parametrize("entrypoint", INTERACTIVE_ENTRYPOINTS)
@pytest.mark.parametrize(("payload", "action"), PAYLOADS, ids=PAYLOAD_IDS)
def test_interactive_session_drives_the_light(tmp_path, payload, action, entrypoint):
    assert run_hook(tmp_path, payload, entrypoint) == f"{action}\n"


@pytest.mark.parametrize("entrypoint", HEADLESS_ENTRYPOINTS)
@pytest.mark.parametrize(("payload", "action"), PAYLOADS, ids=PAYLOAD_IDS)
def test_headless_session_leaves_the_light_alone(tmp_path, payload, action, entrypoint):
    assert run_hook(tmp_path, payload, entrypoint) == ""


def test_a_sub_agents_prompt_also_names_the_agent(tmp_path):
    payload = {
        "hook_event_name": "PermissionRequest",
        "tool_name": "Bash",
        "agent_id": "a0138dce97181ee49",
        "agent_type": "fork",
    }
    assert (
        run_hook(tmp_path, payload, "cli")
        == "blocked\nblocked-agent:a0138dce97181ee49\n"
    )


class Server:
    """A private tmux server holding one pane, with claude-state.conf sourced, where the script applies its actions."""

    def __init__(self):
        # A short directory: a socket path must fit in 108 bytes.
        self.directory = tempfile.mkdtemp(prefix="tmux-state-", dir="/tmp")
        self.socket = f"{self.directory}/socket"
        self.tmux("-f", "/dev/null", "new-session", "-d", "sleep 600")
        self.tmux("source-file", str(STATE_CONF))
        self.pane = self.tmux("display", "-p", "#{pane_id}")
        self.apply("session-start")

    def tmux(self, *arguments):
        result = subprocess.run(
            ["tmux", "-S", self.socket, *arguments],
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout.strip()

    def apply(self, action):
        # The script's own tmux calls find this server through TMUX, as they find the user's from inside a pane.
        environment = {"PATH": os.environ["PATH"], "TMUX": f"{self.socket},0,0"}
        subprocess.run(
            ["bash", str(STATE_FILE), "--apply", self.pane, action],
            env=environment,
            check=True,
        )

    def title(self, title):
        self.tmux("select-pane", "-t", self.pane, "-T", title)

    def read(self):
        """The latch, the agents asking, and the verdict the navigator and the status bar draw."""
        return self.tmux(
            "display",
            "-p",
            "-t",
            self.pane,
            "#{@claude-blocked}|#{@claude-blocked-agents}|#{E:@claude-pane-verdict}",
        )

    def close(self):
        subprocess.run(["tmux", "-S", self.socket, "kill-server"], check=False)
        shutil.rmtree(self.directory, ignore_errors=True)


@pytest.fixture
def server():
    server = Server()
    yield server
    server.close()


def test_a_forks_prompt_stays_blocked_through_the_main_turns_until_work_resumes(
    server,
):
    server.title("◐ task")
    server.title("✳ task")
    server.apply("blocked")
    server.apply("blocked-agent:a1")
    assert server.read() == "1|a1 |B"
    # A task notification starts a turn and the turn ends, both while the fork's prompt still waits.
    server.apply("turn-start")
    server.apply("turn-end")
    assert server.read() == "1|a1 |B"
    server.title("◑ task")
    assert server.read() == "||W"


def test_two_agents_asking_are_both_named(server):
    server.title("✳ task")
    server.apply("blocked")
    server.apply("blocked-agent:a1")
    server.apply("blocked")
    server.apply("blocked-agent:a2")
    assert server.read() == "1|a1 a2 |B"


def test_a_spinner_frame_before_the_dialog_keeps_the_latch(server):
    # PreToolUse(AskUserQuestion) latches while the turn still spins; the dialog turns the title idle after it.
    server.title("◐ task")
    server.apply("blocked")
    server.title("◑ task")
    server.title("✳ task")
    assert server.read() == "1||B"


def test_a_kitty_probe_put_back_keeps_the_latch(server):
    server.title("✳ task")
    server.apply("blocked")
    server.title("Gi=31,s=1,v=1,a=q,t=d,f=24;AAAA")
    assert server.tmux("display", "-p", "-t", server.pane, "#{pane_title}") == "✳ task"
    assert server.read() == "1||B"


@pytest.mark.parametrize("agent_id", ["", "a1 a2", "#{pane_id}", "a1;kill-server"])
def test_an_agent_id_that_is_not_one_is_left_out(server, agent_id):
    server.title("✳ task")
    server.apply("blocked")
    server.apply(f"blocked-agent:{agent_id}")
    assert server.read() == "1||B"


def test_the_session_ending_clears_the_latch_and_the_agents(server):
    server.title("✳ task")
    server.apply("blocked")
    server.apply("blocked-agent:a1")
    server.apply("session-end")
    assert server.read() == "||"


def test_outside_the_bubble_both_lines_reach_the_pane(server):
    server.title("✳ task")
    payload = {"hook_event_name": "PermissionRequest", "agent_id": "a1"}
    environment = {
        "PATH": os.environ["PATH"],
        "TMUX": f"{server.socket},0,0",
        "TMUX_PANE": server.pane,
    }
    subprocess.run(
        ["bash", str(STATE_FILE)],
        input=json.dumps({"session_id": "test", **payload}),
        env=environment,
        text=True,
        check=True,
    )
    assert server.read() == "1|a1 |B"
