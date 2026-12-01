"""Claude Code sessions by name: whether a review has been taken up, in an inbox window or by hand, and how to get back.

A running session names itself in ~/.claude/sessions/<pid>.json.
Each session also writes its name into its transcript as a "custom-title" record every time it starts,
so the name outlives it: ~/.claude/projects/<project>/<id>.jsonl,
with the sessions of a worktree in a project folder of their own.
The last such record is the session's name now.
A name with a suffix is the same session, as cc cuts a session name for its window:
x-review-pr-123#2 counts as x-review-pr-123, and x-review-pr-1230 does not.
"""

import json
import os
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

# Where cc cuts a session name for its window name (_claude_window_session_name in ../initialize.zsh).
SUFFIX_MARKS = "+/@#.!?"


@dataclass(frozen=True)
class Session:
    id: str
    name: str
    live: bool
    active_at: (
        datetime  # now for a live session; else when its transcript was last written
    )
    status: str = ""  # busy or idle, for a live session


def same_name(found: str, name: str) -> bool:
    if found == name:
        return True
    if not found.startswith(name):
        return False
    after = found[len(name)]
    return after in SUFFIX_MARKS or after.isspace()


def live_sessions(claude_path: Path, name: str) -> list[Session]:
    """Running sessions by that name. A file whose process has gone, after a crash, does not count."""
    sessions = []
    for path in (claude_path / "sessions").glob("*.json"):
        try:
            record = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if not same_name(record.get("name") or "", name):
            continue
        if not Path("/proc", path.stem).exists():
            continue
        sessions.append(
            Session(
                id=record.get("sessionId", ""),
                name=record["name"],
                live=True,
                active_at=datetime.now(timezone.utc),
                status=record.get("status", ""),
            )
        )
    return sessions


def transcript_name(path: Path) -> str:
    """The session's name now: its transcript's last custom-title record."""
    name = ""
    with path.open(encoding="utf-8", errors="replace") as transcript:
        for line in transcript:
            if '"custom-title"' not in line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if record.get("type") == "custom-title":
                name = record.get("customTitle") or ""
    return name


def past_sessions(claude_path: Path, name: str, rg: str) -> list[Session]:
    """Sessions whose transcript ever carried that name, by ripgrep over every project, as there are thousands."""
    projects = claude_path / "projects"
    found = subprocess.run(
        [
            rg,
            "--files-with-matches",
            "--fixed-strings",
            "--no-ignore",
            "--hidden",
            "--max-depth",
            "2",
        ]
        + ["--glob", "*.jsonl", "--regexp", f'"customTitle":"{name}', str(projects)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if found.returncode not in (0, 1):
        raise RuntimeError(f"rg failed: {found.stderr.strip()}")
    sessions = []
    for line in found.stdout.splitlines():
        path = Path(line)
        current = transcript_name(path)
        if not same_name(current, name):
            continue
        sessions.append(
            Session(
                id=path.stem,
                name=current,
                live=False,
                active_at=datetime.fromtimestamp(path.stat().st_mtime, timezone.utc),
            )
        )
    return sessions


def find(claude_path: Path, name: str, rg: str) -> list[Session]:
    """Every session by that name, a running one before its own transcript."""
    live = live_sessions(claude_path, name)
    running = {session.id for session in live}
    return live + [
        session
        for session in past_sessions(claude_path, name, rg)
        if session.id not in running
    ]


def latest(sessions: list[Session]) -> Session | None:
    """The session to go back to: a running one, else the one active last."""
    if not sessions:
        return None
    return max(sessions, key=lambda session: (session.live, session.active_at))


def claude_path() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
