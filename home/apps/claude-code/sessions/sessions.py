"""Claude Code sessions by name: whether an inbox item has been taken up, in its window or by hand, how to get back,
and which number the next session of a name takes (names.py).

A running session names itself in ~/.claude/sessions/<pid>.json, with its status and when that last changed.
Each session also writes its name into its transcript as a "custom-title" record every time it starts,
so the name outlives it: ~/.claude/projects/<project>/<id>.jsonl,
with the sessions of a worktree in a project folder of their own.
The last such record is the session's name now.
A name with a suffix is the same session, as cc cuts a session name for its window:
x-review-pr-123#2 counts as x-review-pr-123, and x-review-pr-1230 does not.
"""

import glob
import json
import os
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

# Where cc cuts a session name for its window name (_claude_window_session_name in ../initialize.zsh).
SUFFIX_MARKS = "+/@#.!?"
# Transcripts handed to one ripgrep run.
BATCH = 1000


@dataclass(frozen=True)
class Session:
    id: str
    name: str
    live: bool
    # For a live session, now while it works, else when it stopped; for a past one, when its transcript was last written.
    active_at: datetime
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
        status = record.get("status", "")
        changed = record.get("statusUpdatedAt")
        # An idle session was last active when it went idle; one in any other status, busy or in a shell, is at work.
        active_at = (
            datetime.fromtimestamp(changed / 1000, timezone.utc)
            if status == "idle" and isinstance(changed, (int, float))
            else datetime.now(timezone.utc)
        )
        sessions.append(
            Session(
                id=record.get("sessionId", ""),
                name=record["name"],
                live=True,
                active_at=active_at,
                status=status,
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


def project_prefix(checkout: str) -> str:
    """The start of the project folder names Claude Code gives sessions in the checkout and in its worktrees:
    the path with every character but a letter or digit made a hyphen, so /srv/code/webapp is -srv-code-webapp.
    """
    return re.sub(r"[^A-Za-z0-9]", "-", checkout.rstrip("/"))


def transcripts(claude_path: Path, prefix: str, since: float | None) -> list[Path]:
    """The transcripts of the projects whose folder name starts with prefix, written at or after since if it is given.
    Sub-agents' transcripts lie a folder deeper and are not listed."""
    found = []
    for project in (claude_path / "projects").glob(f"{glob.escape(prefix)}*"):
        for transcript in project.glob("*.jsonl"):
            try:
                if since is None or transcript.stat().st_mtime >= since:
                    found.append(transcript)
            except OSError:
                continue
    return found


def past_sessions(
    claude_path: Path, name: str, rg: str, prefix: str = "", since: float | None = None
) -> list[Session]:
    """Sessions whose transcript ever carried that name, found by ripgrep, as there are thousands of transcripts:
    only in the projects whose folder name starts with prefix, every project when it is empty,
    and only among the transcripts written at or after since when it is given."""
    paths = transcripts(claude_path, prefix, since)
    matches = []
    # In batches, so thousands of transcripts never run past the length a command line may have.
    for start in range(0, len(paths), BATCH):
        found = subprocess.run(
            [rg, "--files-with-matches", "--fixed-strings", "--no-ignore", "--hidden"]
            + ["--regexp", f'"customTitle":"{name}', "--"]
            + [str(path) for path in paths[start : start + BATCH]],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if found.returncode not in (0, 1):
            raise RuntimeError(f"rg failed: {found.stderr.strip()}")
        matches += found.stdout.splitlines()
    sessions = []
    for line in matches:
        path = Path(line)
        try:
            current = transcript_name(path)
            active_at = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        except OSError:
            continue
        if not same_name(current, name):
            continue
        sessions.append(
            Session(id=path.stem, name=current, live=False, active_at=active_at)
        )
    return sessions


def find(
    claude_path: Path, name: str, rg: str, prefix: str = "", since: float | None = None
) -> list[Session]:
    """Every session by that name, a running one before its own transcript (see past_sessions for prefix and since)."""
    live = live_sessions(claude_path, name)
    running = {session.id for session in live}
    return live + [
        session
        for session in past_sessions(claude_path, name, rg, prefix, since)
        if session.id not in running
    ]


def latest(sessions: list[Session]) -> Session | None:
    """The session to go back to: a running one, else the one active last."""
    if not sessions:
        return None
    return max(sessions, key=lambda session: (session.live, session.active_at))


def claude_path() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
