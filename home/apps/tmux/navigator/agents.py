"""What a Claude Code session runs beside its own turn, drawn under its pane: sub-agents (nested up to MAX_DEPTH),
workflows, shells started in the background, and monitors.

All of it comes from what Claude Code itself writes as it goes (2.1.325),
not from hooks, whose sub-agent events are lossy, nor from the screen:
- ~/.claude/sessions/<pid>.json, named by the PID of the Claude Code process:
  sessionId, status ("busy" or "idle"), statusUpdatedAt (when that began) and startedAt.
- The session's directory, ~/.claude/projects/<slug>/<sessionId>/
  (in the bubble's state overlay for a project other than the one it was launched in),
  beside its transcript, <sessionId>.jsonl;
  both move to another slug's directory as the session's working directory changes (EnterWorktree, ExitWorktree):
  - subagents/agent-<id>.meta.json and agent-<id>.jsonl for every Agent call and fork.
    A background agent's meta gains "finished" when it ends; a foreground one has ended when its transcript ends its turn.
    An agent stopped mid-turn ends its transcript with "[Request interrupted by user…]", and that is all Claude's TaskStop leaves;
    Stan's x in the background tasks also marks the meta "stoppedByUser"
    (or, when that write fails, creates agent-<id>.stopped-by-user beside it).
  - subagents/workflows/<run>/journal.jsonl, appended as a workflow's agents start and return;
    workflows/scripts/<name>-<run>.js, written as the run starts; workflows/<run>.json, written only once it has ended.
- A shell in the background is a child of the Claude Code process writing to tasks/<id>.output,
  as the shell of a foreground Bash call does too; the transcript records the background one's ID as backgroundTaskId.
  A ! command's shell writes to such a file as well.
  A shell whose command is a sleep is a timer, drawn as the time it wakes: when the sleep started, plus how long it sleeps.
- A monitor is a child of the Claude Code process too, started the same way as a Bash call's shell (bash -c "… eval '<command>' …"),
  but it writes to a socket, as Claude Code's MCP servers do.
  Only the transcript tells it apart: the Monitor call that started it, with that command and a description.

- A cron job lives in the Claude Code process alone (unless made durable), so only the transcript tells of it:
  the CronCreate call with its expression, its result with the job's ID and when it first fires,
  a scheduled_task_fire entry each time it fires (a one-shot job is then gone), and the CronDelete call that cancels it.

Every look is bounded: a JSON file is parsed again only when its size or modification time changed,
and a session's transcript or a journal is read from where the last look ended, so the whole of it only the first time;
of the transcript, only the lines that may tell of a shell, a monitor or a cron job are kept. Nothing is written.
"""

import json
import math
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime

import cron
import processes
from model import Branch, Session

# Claude Code's process as /proc names it: .claude-unwrapped, cut to 15 characters.
CLAUDE_COMMAND = ".claude-unwrapp"
MAX_DEPTH = 3  # sub-agents nested deeper are not drawn
# Of an agent's transcript, read when it changes: where the end of its turn is.
TAIL_BYTES = 64 * 1024
CHUNK_BYTES = 1024 * 1024  # how much of a file is read at a time
# A session sleeps deeply once it has been idle this long, with its next timer at least this far away.
DEEP_SLEEP_SECONDS = 5 * 60
# A session's status while its turn is over: "shell" is Claude Code's idle while a background shell still runs (2.1.334).
IDLE_STATUSES = {"idle", "shell"}
SHELL_KINDS = {"shell", "timer"}  # a background shell's branch: a timer while it sleeps
# How soon after its shell a sleep starts to be the first thing the shell runs.
OPENING_SECONDS = 5.0
FIND_AGAIN_SECONDS = (
    10.0  # how long before a session directory not found yet is looked for again
)
SPAWN_LOOKS = 5  # how many looks a nested agent's parent is searched for before it hangs under the session

INTERRUPTED = "[Request interrupted by user"  # "…]" or "… for tool use]"
BACKGROUND_TASK = re.compile(r'"backgroundTaskId"\s*:\s*"(\w+)"')
TASK_OUTPUT = re.compile(r"/tasks/(\w+)\.output$")
MONITOR = "Monitor"  # the tool, as a transcript's tool_use names it
CRON_CREATE, CRON_DELETE = "CronCreate", "CronDelete"
CRON_FIRE = "scheduled_task_fire"  # a system entry's subtype
MAX_SHIFT_SECONDS = (
    30 * 60
)  # the most Claude Code's scheduler moves a fire from its cron match
# The lines of a session's transcript the scan reads: a background shell's ID, a Monitor or cron call,
# a CronCreate's result (it names neither tool) and a cron job firing.
TRANSCRIPT_MARKERS = (
    b'"backgroundTaskId"',
    f'"{MONITOR}"'.encode(),
    b'"Cron',
    b'"nextFireAt"',
    CRON_FIRE.encode(),
)
LABEL_WIDTH = 60  # of a shell's command
SHELLS = {"bash", "sh", "zsh", "dash"}
# Programs that start the real command in a child of their own: bwrap's sandbox (Plannotator runs in one), a timeout,
# setsid. A shell's label is the command below them.
WRAPPERS = {"bwrap", "timeout", "setsid"}
SLEEP = "sleep"
# What a sleep's duration may end in, as GNU sleep reads it; it sleeps for the sum of its arguments.
SLEEP_UNITS = {"s": 1, "m": 60, "h": 60 * 60, "d": 24 * 60 * 60}


def signature(path: str) -> tuple[int, int] | None:
    """What changes when a file does: its modification time and size."""
    try:
        status = os.stat(path)
    except OSError:
        return None
    return status.st_mtime_ns, status.st_size


def modified(path: str) -> float:
    found = signature(path)
    return found[0] / 1e9 if found else 0.0


class Files:
    """JSON files, parsed again only when they change; one half written keeps what it said last."""

    def __init__(self):
        self.parsed: dict[str, tuple[tuple[int, int], object]] = {}

    def json(self, path: str):
        found = signature(path)
        if found is None:
            self.parsed.pop(path, None)
            return None
        cached = self.parsed.get(path)
        if cached and cached[0] == found:
            return cached[1]
        try:
            with open(path, "rb") as handle:
                value = json.loads(handle.read())
        except (OSError, ValueError):
            return cached[1] if cached else None
        self.parsed[path] = (found, value)
        return value


def read_tail(path: str, limit: int = TAIL_BYTES) -> list[str]:
    """The whole lines among the last limit bytes of a file."""
    try:
        with open(path, "rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            start = max(0, size - limit)
            handle.seek(start)
            data = handle.read(size - start)
    except OSError:
        return []
    if start:
        data = data.partition(b"\n")[2]
    return data.decode(errors="replace").splitlines()


class Appended:
    """The whole lines a file that only grows has gained since the last look, from its start the first time;
    given markers, only the lines holding one of them, so a long file read whole costs little memory.
    """

    def __init__(self, path: str, markers: tuple[bytes, ...] = ()):
        self.path, self.markers = path, markers
        self.offset = 0
        self.rest = b""  # the start of a line not finished yet

    def kept(self, data: bytes) -> list[bytes]:
        """The lines of data that hold a marker, in order; all of them without markers.
        Markers are searched for in the whole of data, as most lines hold none."""
        if not self.markers:
            return [line for line in data.split(b"\n") if line]
        starts: set[int] = set()
        for marker in self.markers:
            at = data.find(marker)
            while at >= 0:
                start = data.rfind(b"\n", 0, at) + 1
                starts.add(start)
                end = data.find(b"\n", at)
                at = data.find(marker, end) if end >= 0 else -1
        kept = []
        for start in sorted(starts):
            end = data.find(b"\n", start)
            kept.append(data[start : end if end >= 0 else len(data)])
        return kept

    def lines(self) -> list[str]:
        found = signature(self.path)
        if found is None:
            return []
        size = found[1]
        if size < self.offset:  # replaced by a shorter file: read it afresh
            self.offset, self.rest = 0, b""
        lines: list[str] = []
        try:
            with open(self.path, "rb") as handle:
                handle.seek(self.offset)
                while self.offset < size:
                    chunk = handle.read(min(CHUNK_BYTES, size - self.offset))
                    if not chunk:
                        break
                    self.offset += len(chunk)
                    complete, _, self.rest = (self.rest + chunk).rpartition(b"\n")
                    lines += [
                        line.decode(errors="replace") for line in self.kept(complete)
                    ]
        except OSError:
            pass
        return lines


def holds(path: str, needle: bytes) -> bool:
    """Whether a file holds needle anywhere, read a chunk at a time."""
    try:
        with open(path, "rb") as handle:
            tail = b""
            while chunk := handle.read(CHUNK_BYTES):
                if needle in tail + chunk:
                    return True
                tail = chunk[-len(needle) :]
    except OSError:
        pass
    return False


def parsed(lines: list[str]):
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            yield entry


def turn_ended(lines: list[str]) -> bool:
    """Whether an agent's transcript ends its turn:
    its last assistant message stops for good, or only hands back a workflow agent's StructuredOutput.
    """
    for entry in reversed(list(parsed(lines))):
        if entry.get("type") != "assistant":
            continue
        message = entry.get("message") or {}
        if message.get("stop_reason") in ("end_turn", "stop_sequence"):
            return True
        content = message.get("content") or []
        tools = [
            part.get("name")
            for part in content
            if isinstance(part, dict) and part.get("type") == "tool_use"
        ]
        return tools == ["StructuredOutput"]
    return False


def interrupted(lines: list[str]) -> bool:
    """Whether an agent's transcript ends stopped:
    its last message is the note Claude Code adds when the agent is stopped mid-turn.
    A message sent to it afterwards resumes it, and is then the last.
    """
    # A running agent's transcript changes every few seconds: most looks need no parsing at all.
    if not any(INTERRUPTED in line for line in lines):
        return False
    for entry in parsed(lines[::-1]):
        if entry.get("type") == "assistant":
            return False
        if entry.get("type") != "user":
            continue
        content = (entry.get("message") or {}).get("content")
        if isinstance(content, str):
            return content.startswith(INTERRUPTED)
        texts = [
            part.get("text")
            for part in content or []
            if isinstance(part, dict) and part.get("type") == "text"
        ]
        return any(
            isinstance(text, str) and text.startswith(INTERRUPTED) for text in texts
        )
    return False


def find_claude(pid: str, root: str) -> str:
    """The Claude Code process at or below pid, else nothing."""
    pending, seen = [pid], set()
    while pending:
        current = pending.pop(0)
        if not current or current in seen:
            continue
        seen.add(current)
        if processes.command_name(current, root) == CLAUDE_COMMAND:
            return current
        pending += processes.children(current, root)
    return ""


BOOT_TIMES: dict[str, int] = {}  # by /proc root


def boot_time(root: str) -> int:
    if root not in BOOT_TIMES:
        with open(f"{root}/stat") as handle:
            BOOT_TIMES[root] = next(
                int(line.split()[1]) for line in handle if line.startswith("btime ")
            )
    return BOOT_TIMES[root]


def process_start(pid: str, root: str) -> float:
    """When the process started, in seconds since the epoch; 0 when it is gone."""
    try:
        with open(f"{root}/{pid}/stat") as handle:
            fields = handle.read().rpartition(")")[2].split()
        boot = boot_time(root)
    except (OSError, StopIteration, ValueError):
        return 0.0
    # starttime is the 22nd field of stat, the 20th after the command's closing parenthesis, in clock ticks since boot.
    return boot + int(fields[19]) / os.sysconf("SC_CLK_TCK")


def output(pid: str, root: str) -> str:
    """Where the process writes: a file's path, "socket:[…]", else nothing."""
    try:
        return os.readlink(f"{root}/{pid}/fd/1")
    except OSError:
        return ""


def task_id(target: str) -> str:
    """The task whose output file a process writes to, as Claude Code's shells do, else nothing."""
    match = TASK_OUTPUT.search(target)
    return match[1] if match else ""


def monitor_calls(line: str) -> dict[str, str]:
    """The Monitor calls in a transcript line: each one's command, with its description."""
    calls = {}
    for entry in parsed([line]):
        if entry.get("type") != "assistant":
            continue
        content = (entry.get("message") or {}).get("content")
        for part in content if isinstance(content, list) else []:
            if not isinstance(part, dict) or part.get("name") != MONITOR:
                continue
            arguments = part.get("input")
            if part.get("type") != "tool_use" or not isinstance(arguments, dict):
                continue
            command = arguments.get("command")
            description = arguments.get("description")
            if isinstance(command, str) and command:
                calls[command] = description if isinstance(description, str) else ""
    return calls


def started_by(script: str, command: str) -> bool:
    """Whether a shell's command line runs command as Claude Code wraps it: eval '…', each ' in it written '"'"'."""
    return "eval '" + command.replace("'", "'\"'\"'") + "'" in script


def raw_command_line(pid: str, root: str) -> str:
    try:
        with open(f"{root}/{pid}/cmdline", "rb") as handle:
            return handle.read().decode(errors="replace")
    except OSError:
        return ""


def program_of(pid: str, root: str, depth: int = 0) -> str:
    """The process a process runs its command in, seen through WRAPPERS to the program they started."""
    children = processes.children(pid, root)
    if processes.command_name(pid, root) in WRAPPERS and children and depth < 4:
        return program_of(children[0], root, depth + 1)
    return pid


def command_line(pid: str, root: str) -> str:
    try:
        with open(f"{root}/{pid}/cmdline", "rb") as handle:
            arguments = handle.read().decode(errors="replace").split("\0")
    except OSError:
        return ""
    arguments = [argument for argument in arguments if argument]
    if not arguments:
        return ""
    text = " ".join([os.path.basename(arguments[0])] + arguments[1:])
    return text[:LABEL_WIDTH]


def sleep_seconds(arguments: list[str]) -> float:
    """How long GNU sleep sleeps given its arguments, each a number with an optional unit; 0 when it can't tell."""
    total = 0.0
    for argument in arguments:
        unit = argument[-1:] if argument[-1:] in SLEEP_UNITS else "s"
        number = argument[:-1] if argument[-1:] in SLEEP_UNITS else argument
        try:
            seconds = float(number) * SLEEP_UNITS[unit]
        except ValueError:
            return 0.0
        if not math.isfinite(seconds) or seconds < 0:
            return 0.0  # infinity, or something sleep refuses
        total += seconds
    return total


def wakes_at(pid: str, root: str) -> float:
    """When a sleep ends, in seconds since the epoch; 0 for any other process, or a sleep that never ends."""
    if processes.command_name(pid, root) != SLEEP:
        return 0.0
    seconds = sleep_seconds(
        [a for a in raw_command_line(pid, root).split("\0") if a][1:]
    )
    started = process_start(pid, root)
    return started + seconds if seconds and started else 0.0


def clock(at: float, now: float) -> str:
    """A moment as a clock shows it: the time alone today, with the day's name on any other day."""
    moment = time.localtime(at)
    if moment[:3] == time.localtime(now)[:3]:
        return time.strftime("%H:%M", moment)
    return time.strftime("%a %H:%M", moment)


@dataclass
class Agent:
    id: str
    label: str
    depth: int  # its spawnDepth: 1 for the session's own, 2 for one an agent spawned
    background: bool
    tool_use_id: str  # the call that spawned it, in its parent's transcript
    started_at: float  # when its meta was written, as it was spawned
    parent: str | None = (
        None  # the agent that spawned it; "" for the session; None while not found yet
    )
    parent_looks: int = 0
    running: bool = True
    stopped: bool = False  # ended by a stop rather than finishing
    ended_at: float = 0.0
    transcript: tuple[int, int] | None = (
        None  # its transcript's signature when last read
    )
    interrupted: bool = False  # whether its transcript ended stopped when last read


@dataclass
class WorkflowRun:
    run: str
    name: str
    journal: Appended
    agents: dict[str, list] = field(
        default_factory=dict
    )  # ID → [label, running, ended_at]
    phase: str = ""
    ended_at: float = 0.0  # 0 while it runs


@dataclass
class Shell:
    label: str
    running: bool = True
    ended_at: float = 0.0
    wakes_at: float = 0.0  # when the sleep it runs ends; 0 while it runs anything else
    started_at: float = 0.0  # of the shell
    # Its sleep is the first thing it runs, as Claude's "sleep 900; echo …" is, rather than a step of a longer script.
    opens_with_sleep: bool = False


@dataclass
class CronJob:
    recurring: bool
    expression: str
    schedule: (
        str  # as Claude Code words it, shown when the next fire can't be worked out
    )
    fires_at: float  # its next fire; 0 when it can't be worked out
    # How far the scheduler moves each fire from its cron match, the same every time for a job.
    # The job is drawn at its match, the time it was asked for, while it actually fires this much off.
    shift: float = 0.0
    expires_at: float = 0.0  # a recurring job's last fire comes after this
    ended_at: float = 0.0  # 0 while it is scheduled
    stopped: bool = False  # cancelled rather than done


@dataclass
class SessionState:
    session_id: str
    started_at: (
        float  # of the Claude Code process; anything older belongs to an earlier one
    )
    directory: str = ""
    looked_for_at: float = 0.0
    files: Files = field(default_factory=Files)
    transcript: Appended | None = None
    background_ids: set[str] = field(default_factory=set)
    agents: dict[str, Agent] = field(default_factory=dict)
    ignored: set[str] = field(
        default_factory=set
    )  # agents and runs from before started_at
    agents_listed: tuple[int, int] | None = None
    workflows: dict[str, WorkflowRun] = field(default_factory=dict)
    workflows_listed: tuple[int, int] | None = None
    shells: dict[str, Shell] = field(default_factory=dict)
    monitor_calls: dict[str, str] = field(
        default_factory=dict
    )  # a Monitor call's command → its description, the latest call's
    command_lines: dict[str, str] = field(
        default_factory=dict
    )  # of the children writing to a socket, by process
    monitors: dict[str, Shell] = field(default_factory=dict)  # by process
    cron_calls: dict[str, tuple[str, float]] = field(
        default_factory=dict
    )  # a CronCreate call waiting for its result: its expression and when it was made, by the call's ID
    crons: dict[str, "CronJob"] = field(default_factory=dict)  # by job ID


class Scanner:
    """Gives each Claude Code pane its branches, from one look a second; it keeps what it found between looks,
    so a branch that ended keeps its tick (its cross, when stopped) for the linger time and nothing unchanged is read twice.
    """

    def __init__(self, home: str, proc_root: str = "/proc", state_home: str = ""):
        self.claude_root = f"{home}/.claude"
        state_home = (
            state_home or os.environ.get("XDG_STATE_HOME") or f"{home}/.local/state"
        )
        self.overlay_root = f"{state_home}/claude-cc/projects"
        self.proc_root = proc_root
        self.claude_pids: dict[str, str] = {}  # pane process → its Claude Code process
        self.records = Files()  # ~/.claude/sessions/<pid>.json, by path
        self.sessions: dict[str, SessionState] = (
            {}
        )  # by Claude Code process and session
        self.last: dict[str, list[Branch]] = (
            {}
        )  # by pane process, for a look that fails
        # When the session became idle, by pane process; 0 while it is not.
        self.idle_since: dict[str, float] = {}

    def attach(self, sessions: list[Session], now: float, linger: float) -> None:
        """Gives every Claude Code pane in sessions its branches; forgets the sessions no pane runs any more."""
        live: set[str] = set()
        for session in sessions:
            for window in session.windows:
                for pane in window.panes:
                    if not pane.state or not pane.pid:
                        continue
                    try:
                        pane.branches = self.branches(pane.pid, now, linger, live)
                    except (
                        Exception
                    ):  # an unexpected file must never take the navigator down
                        pane.branches = self.last.get(pane.pid, [])
                    mark_blocked(pane.branches, pane.blocked_agents)
                    pane.asleep = deep_sleep(
                        pane.state,
                        pane.branches,
                        self.idle_since.get(pane.pid, 0.0),
                        now,
                    )
                    self.last[pane.pid] = pane.branches
        for key in list(self.sessions):
            if key not in live:
                del self.sessions[key]
        panes = {
            pane.pid
            for session in sessions
            for window in session.windows
            for pane in window.panes
        }
        for pid in list(self.last):
            if pid not in panes:
                del self.last[pid]
                self.claude_pids.pop(pid, None)
                self.idle_since.pop(pid, None)

    def branches(
        self, pane_pid: str, now: float, linger: float, live: set[str]
    ) -> list[Branch]:
        claude_pid = self.claude_pid(pane_pid)
        if not claude_pid:
            return []
        record = self.records.json(f"{self.claude_root}/sessions/{claude_pid}.json")
        if not isinstance(record, dict) or not record.get("sessionId"):
            return []
        key = f"{claude_pid}:{record['sessionId']}"
        live.add(key)
        state = self.sessions.get(key)
        if state is not None and moved(state):
            state = None
        if state is None:
            started_at = float(record.get("startedAt") or 0) / 1000
            state = self.sessions[key] = SessionState(record["sessionId"], started_at)
        if not self.locate(state, now):
            return []
        busy = record.get("status") == "busy"
        idle = record.get("status") in IDLE_STATUSES
        self.idle_since[pane_pid] = (
            float(record.get("statusUpdatedAt") or 0) / 1000 if idle else 0.0
        )
        # When the current busy spell began; whatever the turn runs in the foreground started after it.
        busy_since = float(record.get("statusUpdatedAt") or 0) / 1000 if busy else now
        self.scan_agents(state, busy, busy_since)
        branches = self.agent_tree(state, now, linger)
        branches += self.scan_workflows(state, now, linger)
        branches += self.scan_shells(state, claude_pid, busy, busy_since, now, linger)
        return branches

    def claude_pid(self, pane_pid: str) -> str:
        known = self.claude_pids.get(pane_pid)
        if known and processes.command_name(known, self.proc_root) == CLAUDE_COMMAND:
            return known
        found = find_claude(pane_pid, self.proc_root)
        self.claude_pids[pane_pid] = found
        return found

    def locate(self, state: SessionState, now: float) -> bool:
        """Finds the session's directory, in the projects directory or the bubble's overlay, at most once in a while."""
        if state.directory:
            return True
        if now - state.looked_for_at < FIND_AGAIN_SECONDS:
            return False
        state.looked_for_at = now
        candidates = [f"{self.claude_root}/projects"]
        try:
            candidates += [
                f"{self.overlay_root}/{bubble}"
                for bubble in os.listdir(self.overlay_root)
            ]
        except OSError:
            pass
        for projects in candidates:
            try:
                slugs = os.listdir(projects)
            except OSError:
                continue
            for slug in slugs:
                directory = f"{projects}/{slug}/{state.session_id}"
                if os.path.isdir(directory) or os.path.exists(directory + ".jsonl"):
                    state.directory = directory
                    state.transcript = Appended(
                        directory + ".jsonl", TRANSCRIPT_MARKERS
                    )
                    return True
        return False

    def scan_agents(self, state: SessionState, busy: bool, busy_since: float) -> None:
        directory = f"{state.directory}/subagents"
        listed = signature(directory)
        if listed != state.agents_listed:
            state.agents_listed = listed
            # Claude Code replaces a meta to rewrite it,
            # so a changed listing is also how a background agent that finished shows it was resumed
            # (a child it waited for returned, or it was sent a message).
            for agent in state.agents.values():
                if agent.background and not agent.running:
                    self.update_agent(state, agent, busy, busy_since)
            try:
                names = os.listdir(directory)
            except OSError:
                names = []
            for name in names:
                if not (name.startswith("agent-") and name.endswith(".meta.json")):
                    continue
                agent_id = name[len("agent-") : -len(".meta.json")]
                if agent_id in state.agents or agent_id in state.ignored:
                    continue
                if not self.add_agent(state, agent_id):
                    state.agents_listed = (
                        None  # its meta was half written: list again next look
                    )
        # A background agent that was stopped is looked at every time too:
        # a message sent to it resumes it, and its transcript grows only after its meta was replaced.
        for agent in sorted(state.agents.values(), key=lambda a: a.depth):
            if agent.running or agent.background and agent.stopped:
                self.update_agent(state, agent, busy, busy_since)

    def add_agent(self, state: SessionState, agent_id: str) -> bool:
        path = f"{state.directory}/subagents/agent-{agent_id}"
        started_at = modified(path + ".meta.json")
        if max(started_at, modified(path + ".jsonl")) < state.started_at:
            state.ignored.add(agent_id)
            return True
        meta = state.files.json(path + ".meta.json")
        if not isinstance(meta, dict):
            return False
        depth = meta.get("spawnDepth")
        # Agent team members stay idle on purpose rather than finish, and are not drawn.
        if meta.get("taskKind") == "in_process_teammate" or depth == 0:
            state.ignored.add(agent_id)
            return True
        parent = "" if not isinstance(depth, int) or depth <= 1 else None
        state.agents[agent_id] = Agent(
            agent_id,
            str(meta.get("name") or meta.get("description") or "agent"),
            depth if isinstance(depth, int) and depth > 0 else 1,
            meta.get("requestShape") == "background",
            str(meta.get("toolUseId") or ""),
            started_at,
            # Newer metas name the agent that spawned this one; for older ones it is searched for.
            parent=str(meta.get("parentAgentId") or "") or parent,
        )
        return True

    def update_agent(
        self, state: SessionState, agent: Agent, busy: bool, busy_since: float
    ) -> None:
        path = f"{state.directory}/subagents/agent-{agent.id}"
        if agent.parent is None:
            self.find_parent(state, agent)
        lines = self.read_transcript(agent, path + ".jsonl")
        if agent.background:
            meta = state.files.json(path + ".meta.json")
            if not isinstance(meta, dict):
                return
            stopped = (
                agent.interrupted
                or bool(meta.get("stoppedByUser"))
                or os.path.exists(path + ".stopped-by-user")
            )
            ended = stopped or bool(meta.get("finished"))
            agent.running, agent.stopped = not ended, stopped
            agent.ended_at = (
                max(modified(path + ".meta.json"), modified(path + ".jsonl"))
                if ended
                else 0.0
            )
            return
        # A foreground agent runs only within its parent's own run: the session's current busy spell, or a running agent.
        parent = state.agents.get(agent.parent or "")
        if parent is not None:
            parent_running = parent.running
        else:
            parent_running = busy and agent.started_at >= busy_since - 1
        ended = lines is not None and turn_ended(lines)
        if ended or agent.interrupted or not parent_running:
            agent.running, agent.stopped = False, agent.interrupted
            agent.ended_at = modified(path + ".jsonl")

    def read_transcript(self, agent: Agent, path: str) -> list[str] | None:
        """The end of the agent's transcript when it changed since the last look, else nothing."""
        found = signature(path)
        if found == agent.transcript:
            return None
        agent.transcript = found
        lines = read_tail(path)
        agent.interrupted = interrupted(lines)
        return lines

    def find_parent(self, state: SessionState, agent: Agent) -> None:
        """The running agent one level up whose transcript holds the call that spawned agent;
        the session when none does after a few looks."""
        needle = f'"{agent.tool_use_id}"'.encode()
        for candidate in state.agents.values():
            if candidate.depth != agent.depth - 1 or not agent.tool_use_id:
                continue
            if candidate.started_at > agent.started_at or not (
                candidate.running or candidate.ended_at >= agent.started_at
            ):
                continue
            path = f"{state.directory}/subagents/agent-{candidate.id}.jsonl"
            if holds(path, needle):
                agent.parent = candidate.id
                return
        agent.parent_looks += 1
        if agent.parent_looks >= SPAWN_LOOKS or not agent.tool_use_id:
            agent.parent = ""

    def agent_tree(
        self, state: SessionState, now: float, linger: float
    ) -> list[Branch]:
        nodes = {
            agent.id: Branch(
                "agent",
                agent.id,
                agent.label,
                agent.running,
                agent.ended_at,
                stopped=agent.stopped,
            )
            for agent in state.agents.values()
            if agent.depth <= MAX_DEPTH
        }
        roots: list[Branch] = []
        for agent in sorted(state.agents.values(), key=lambda a: (a.started_at, a.id)):
            if agent.id not in nodes:
                continue
            # An agent whose parent was never found hangs under the session.
            parent = nodes.get(agent.parent or "")
            (parent.children if parent else roots).append(nodes[agent.id])
        for root in roots:
            settle(root)
        return shown(roots, now, linger)

    def scan_workflows(
        self, state: SessionState, now: float, linger: float
    ) -> list[Branch]:
        directory = f"{state.directory}/subagents/workflows"
        listed = signature(directory)
        if listed != state.workflows_listed:
            state.workflows_listed = listed
            try:
                runs = os.listdir(directory)
            except OSError:
                runs = []
            for run in runs:
                if run in state.workflows or run in state.ignored:
                    continue
                journal = f"{directory}/{run}/journal.jsonl"
                if (
                    max(modified(journal), modified(f"{directory}/{run}"))
                    < state.started_at
                ):
                    state.ignored.add(run)
                    continue
                state.workflows[run] = WorkflowRun(
                    run,
                    self.workflow_name(state, run),
                    Appended(journal),
                )
        branches = []
        for workflow in state.workflows.values():
            if not workflow.ended_at:
                self.update_workflow(state, workflow, now)
            if workflow.ended_at and now - workflow.ended_at > linger:
                continue
            branches.append(workflow_branch(workflow, now, linger))
        return branches

    def workflow_name(self, state: SessionState, run: str) -> str:
        scripts = f"{state.directory}/workflows/scripts"
        try:
            names = os.listdir(scripts)
        except OSError:
            names = []
        suffix = f"-{run}.js"
        for name in names:
            if name.endswith(suffix):
                return name[: -len(suffix)]
        return "workflow"

    def update_workflow(
        self, state: SessionState, workflow: WorkflowRun, now: float
    ) -> None:
        if workflow.name == "workflow":
            workflow.name = self.workflow_name(state, workflow.run)
        for entry in parsed(workflow.journal.lines()):
            agent_id = str(entry.get("agentId") or "")
            if entry.get("type") == "started" and agent_id:
                workflow.agents[agent_id] = [
                    str(entry.get("label") or "agent"),
                    True,
                    0.0,
                ]
                workflow.phase = str(entry.get("phase") or workflow.phase)
            elif entry.get("type") == "result" and agent_id in workflow.agents:
                workflow.agents[agent_id][1:] = [False, now]
        # The run's own record is written only once it has ended.
        ended = modified(f"{state.directory}/workflows/{workflow.run}.json")
        if ended:
            workflow.ended_at = ended
            for agent in workflow.agents.values():
                if agent[1]:
                    agent[1:] = [False, ended]

    def scan_shells(
        self,
        state: SessionState,
        claude_pid: str,
        busy: bool,
        busy_since: float,
        now: float,
        linger: float,
    ) -> list[Branch]:
        if state.transcript is not None:
            for line in state.transcript.lines():
                state.background_ids.update(BACKGROUND_TASK.findall(line))
                if f'"{MONITOR}"' in line:
                    state.monitor_calls.update(monitor_calls(line))
                if '"Cron' in line or '"nextFireAt"' in line or CRON_FIRE in line:
                    read_cron(state, line)
        alive: dict[str, str] = {}
        sockets: list[str] = []
        for child in processes.children(claude_pid, self.proc_root):
            target = output(child, self.proc_root)
            task = task_id(target)
            if task:
                alive[task] = child
            elif target.startswith("socket:"):
                sockets.append(child)
        for task, pid in alive.items():
            shell = state.shells.get(task)
            if shell is None:
                # A foreground call's shell lives only within the current busy spell,
                # so one from before it, or any while idle, was started in the background.
                background = (
                    task in state.background_ids
                    or not busy
                    or 0 < process_start(pid, self.proc_root) < busy_since
                )
                if not background:
                    continue
                shell = state.shells[task] = Shell(
                    "", started_at=process_start(pid, self.proc_root)
                )
            # The command the shell runs, or the shell itself when it has replaced itself with its one command.
            program = next(
                (
                    program_of(grandchild, self.proc_root)
                    for grandchild in processes.children(pid, self.proc_root)
                ),
                "",
            )
            command = command_line(program, self.proc_root) if program else ""
            if (
                not command
                and processes.command_name(pid, self.proc_root) not in SHELLS
            ):
                program = program_of(pid, self.proc_root)
                command = command_line(program, self.proc_root)
            if command:
                shell.label = command
                shell.wakes_at = wakes_at(program, self.proc_root)
                shell.opens_with_sleep = bool(shell.wakes_at) and (
                    process_start(program, self.proc_root) - shell.started_at
                    < OPENING_SECONDS
                )
            shell.label = shell.label or "shell"
        branches = []
        for task, shell in state.shells.items():
            if shell.running and task not in alive:
                shell.running, shell.ended_at = False, now
            if shell.running or now - shell.ended_at <= linger:
                kind, label = (
                    ("timer", clock(shell.wakes_at, now))
                    if shell.wakes_at
                    else ("shell", f"$ {shell.label}")
                )
                branches.append(
                    Branch(
                        kind,
                        task,
                        label,
                        shell.running,
                        shell.ended_at,
                        # A sleep within a longer script says nothing of when the script ends.
                        wakes_at=shell.wakes_at if shell.opens_with_sleep else 0.0,
                        started_at=shell.started_at,
                    )
                )
        return (
            branches
            + self.scan_monitors(state, sockets, now, linger)
            + cron_branches(state, now, linger)
        )

    def scan_monitors(
        self, state: SessionState, sockets: list[str], now: float, linger: float
    ) -> list[Branch]:
        """The children writing to a socket that a Monitor call started, by their description;
        each child's command line is read once, and only once the session has made a Monitor call.
        """
        alive: set[str] = set()
        if state.monitor_calls:
            state.command_lines = {
                pid: state.command_lines.get(pid)
                or raw_command_line(pid, self.proc_root)
                for pid in sockets
            }
            for pid, script in state.command_lines.items():
                monitor = state.monitors.get(pid)
                if monitor is None or not monitor.running:
                    command = next(
                        (
                            command
                            for command in state.monitor_calls
                            if started_by(script, command)
                        ),
                        None,
                    )
                    if command is None:
                        continue
                    label = state.monitor_calls[command] or command.splitlines()[0]
                    state.monitors[pid] = Shell(label[:LABEL_WIDTH])
                alive.add(pid)
        branches = []
        for pid, monitor in list(state.monitors.items()):
            if monitor.running and pid not in alive:
                monitor.running, monitor.ended_at = False, now
            if monitor.running or now - monitor.ended_at <= linger:
                branches.append(
                    Branch(
                        "monitor", pid, monitor.label, monitor.running, monitor.ended_at
                    )
                )
            else:
                del state.monitors[pid]
        return branches


def moment(entry: dict) -> float:
    """When a transcript entry was written, in seconds since the epoch; 0 when it does not say."""
    stamp = entry.get("timestamp")
    try:
        return (
            datetime.fromisoformat(stamp).timestamp() if isinstance(stamp, str) else 0.0
        )
    except ValueError:
        return 0.0


def read_cron(state: SessionState, line: str) -> None:
    """Follows the session's cron jobs through a transcript line.
    Jobs from before the Claude Code process started died with an earlier one and are left out.
    """
    for entry in parsed([line]):
        at = moment(entry)
        if at < state.started_at:
            continue
        kind = entry.get("type")
        if kind == "system" and entry.get("subtype") == CRON_FIRE:
            fired(state.crons.get(str(entry.get("taskId"))), at)
            continue
        content = (entry.get("message") or {}).get("content")
        parts = (
            [part for part in content if isinstance(part, dict)]
            if isinstance(content, list)
            else []
        )
        if kind == "assistant":
            for part in parts:
                arguments = part.get("input")
                if part.get("type") != "tool_use" or not isinstance(arguments, dict):
                    continue
                if part.get("name") == CRON_CREATE:
                    state.cron_calls[str(part.get("id"))] = (
                        str(arguments.get("cron") or ""),
                        at,
                    )
                elif part.get("name") == CRON_DELETE:
                    job = state.crons.get(str(arguments.get("id")))
                    if job is not None and not job.ended_at:
                        job.ended_at, job.stopped = at, True
        result = entry.get("toolUseResult")
        if kind != "user" or not isinstance(result, dict) or "nextFireAt" not in result:
            continue
        calls = [
            state.cron_calls.pop(str(part.get("tool_use_id")), None) for part in parts
        ]
        expression, made_at = next((call for call in calls if call), ("", at))
        try:
            fires_at = float(result["nextFireAt"]) / 1000
            lifetime = float(result.get("maxAgeMs") or 0) / 1000
        except (TypeError, ValueError):
            continue
        recurring = bool(result.get("recurring"))
        job = CronJob(
            recurring,
            expression,
            str(result.get("humanSchedule") or expression),
            fires_at,
        )
        match = cron.next_after(expression, made_at)
        # A shift beyond the scheduler's own limit means the expression was read otherwise than Claude Code read it.
        if match and abs(fires_at - match) <= MAX_SHIFT_SECONDS:
            job.shift = fires_at - match
        if recurring:
            job.expires_at = made_at + lifetime if lifetime else 0.0
        state.crons[str(result.get("id"))] = job


def fired(job: CronJob | None, at: float) -> None:
    """A one-shot job is done once it fires, as is a recurring one past its lifetime; a recurring one fires next
    at its expression's following match, moved as its first fire was."""
    if job is None or job.ended_at:
        return
    if not job.recurring or job.expires_at and at >= job.expires_at:
        job.ended_at = at
        return
    match = cron.next_after(job.expression, at - job.shift)
    job.fires_at = match + job.shift if match else 0.0


def cron_branches(state: SessionState, now: float, linger: float) -> list[Branch]:
    """The session's cron jobs, soonest first: a one-shot one as the timer it is, a recurring one by its next fire."""
    branches = []
    for job_id, job in sorted(state.crons.items(), key=lambda item: item[1].fires_at):
        if job.ended_at and now - job.ended_at > linger:
            del state.crons[job_id]
            continue
        label = clock(job.fires_at - job.shift, now) if job.fires_at else job.schedule
        branches.append(
            Branch(
                "recurring" if job.recurring else "timer",
                f"cron:{job_id}",
                label,
                not job.ended_at,
                job.ended_at,
                stopped=job.stopped,
                wakes_at=job.fires_at,
            )
        )
    return branches


def deep_sleep(
    state: str, branches: list[Branch], idle_since: float, now: float
) -> str:
    """When a session sleeps deeply, its next wake as a clock shows it, and how many more of what it waits on follow;
    else nothing. It sleeps deeply when it has been idle for DEEP_SLEEP_SECONDS, nothing of it waits to be read,
    all it runs beside its turn are timers and shells that have run for DEEP_SLEEP_SECONDS already,
    and the next timer is more than DEEP_SLEEP_SECONDS away.
    """
    if state != "read" or not idle_since or now - idle_since < DEEP_SLEEP_SECONDS:
        return ""
    running = [branch for branch in branches if branch.running]
    timers = sorted(
        (branch for branch in running if branch.wakes_at),
        key=lambda branch: branch.wakes_at,
    )
    # A shell that has run this long waits on something rather than works, whatever it runs now.
    long_running = [
        branch
        for branch in running
        if not branch.wakes_at
        and branch.kind in SHELL_KINDS
        and branch.started_at
        and now - branch.started_at >= DEEP_SLEEP_SECONDS
    ]
    if not timers or len(timers) + len(long_running) != len(running):
        return ""
    if timers[0].wakes_at - now <= DEEP_SLEEP_SECONDS:
        return ""
    # The next timer as its own row shows it: a cron job at the time it was asked for.
    more = len(running) - 1
    return f"{timers[0].label} +{more}" if more else timers[0].label


def moved(state: SessionState) -> bool:
    """Whether the session's directory and transcript are gone from where they were found:
    Claude Code moves both to another project directory as the session's working directory changes, into a worktree and out.
    Its state is then started afresh, so the next look finds them at once and reads every file from the new place.
    """
    return bool(state.directory) and not (
        os.path.isdir(state.directory) or os.path.exists(state.directory + ".jsonl")
    )


def settle(branch: Branch) -> None:
    """An agent waits for the agents it started:
    it reads as running while any of them runs, and keeps its tick for as long as theirs.
    One that was stopped waits for nothing, but its cross stays for as long as theirs, so they keep their place under it.
    """
    for child in branch.children:
        settle(child)
        if not branch.stopped:
            branch.running = branch.running or child.running
        branch.ended_at = max(branch.ended_at, child.ended_at)


def mark_blocked(branches: list[Branch], agent_ids: frozenset[str]) -> None:
    """Marks the agents whose permission prompts wait, and a workflow whose agent's does:
    its one line stands for its agents until its window's workflows are expanded.
    """
    for branch in branches:
        mark_blocked(branch.children, agent_ids)
        if branch.kind == "workflow":
            branch.blocked = any(child.blocked for child in branch.children)
        else:
            branch.blocked = branch.kind == "agent" and branch.key in agent_ids


def shown(branches: list[Branch], now: float, linger: float) -> list[Branch]:
    kept = []
    for branch in branches:
        branch.children = shown(branch.children, now, linger)
        if branch.running or branch.children or now - branch.ended_at <= linger:
            kept.append(branch)
    return kept


def workflow_branch(workflow: WorkflowRun, now: float, linger: float) -> Branch:
    """One line for the workflow:
    its phase and how many of its started agents are done, counted as Claude Code's own progress line counts them
    (0/2 while both run); its agents as children, shown only when its window's workflows are expanded (Space),
    the running ones first.
    """
    done = sum(1 for agent in workflow.agents.values() if not agent[1])
    detail = ""
    if not workflow.ended_at:
        detail = f"{workflow.phase} {done}/{len(workflow.agents)}".strip()
    children = [
        Branch("agent", agent_id, label, agent_running, ended_at)
        for agent_id, (label, agent_running, ended_at) in workflow.agents.items()
        if agent_running or now - ended_at <= linger
    ]
    children.sort(key=lambda branch: not branch.running)
    return Branch(
        "workflow",
        workflow.run,
        workflow.name,
        not workflow.ended_at,
        workflow.ended_at,
        detail,
        children,
    )
