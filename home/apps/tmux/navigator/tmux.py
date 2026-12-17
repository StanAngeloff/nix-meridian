"""Talking to the tmux server the navigator runs under."""

import fcntl
import hashlib
import os
import subprocess
from contextlib import contextmanager

# Server options, set with set -g; tmux.navigator.conf reads the same names in its formats.
OPEN = "@navigator-open"  # 1 while the navigator is open
PANE = "@navigator-pane"  # the pane the navigator runs in
# The session whose window switches the navigator follows: the one it was opened or opened a window from.
# The phone switches windows in its own session, grouped with default, and must not take the navigator along.
SESSION = "@navigator-session"
# How long an agent, workflow or shell that ended keeps its tick under its pane (agents.py), in seconds; 30 when unset.
DONE_SECONDS = "@navigator-done-seconds"
# The navigator's header, in tmux style markup, for tmux to draw in the border above the navigator's pane when the
# window has a title row (abilities/tmux.pane-names.conf); a pane option, so it goes wherever the navigator goes.
TITLE = "@navigator-title"
WIDGETS = "@navigator-widgets"  # the status bar's widgets while open, in tmux style markup (widgets.py)
WIDTH = "@navigator-width"  # columns of the navigator and of every placeholder
MIN_WINDOW_WIDTH = (
    "@navigator-min-width"  # narrower windows, such as the phone's, get no column
)

# How long a tmux command may take before it counts as failed. While the machine swaps hard, tmux can take seconds to
# answer, and a command given up on leaves its work undone, such as a window left without its column.
# The limit is for a server that never answers.
TIMEOUT_SECONDS = 30


class TmuxError(Exception):
    pass


def tmux(*arguments: str, timeout: float = TIMEOUT_SECONDS) -> str:
    try:
        result = subprocess.run(
            ["tmux", *arguments],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise TmuxError(str(error)) from error
    if result.returncode != 0:
        raise TmuxError(result.stderr.strip())
    return result.stdout


def option(name: str) -> str:
    return tmux("show", "-gqv", name).strip()


def number_option(name: str, default: int) -> int:
    """The option as a number; the default when it is unset, not a number, or tmux did not answer."""
    try:
        return int(option(name) or default)
    except (ValueError, TmuxError):
        return default


@contextmanager
def lock():
    """Serialises the commands that add, move and remove columns, which hooks can start at the same moment.

    One lock per tmux server, keyed by its socket, in the runtime directory.
    """
    socket_path = os.environ.get("TMUX", "").split(",")[0] or tmux(
        "display", "-p", "#{socket_path}"
    )
    key = hashlib.sha256(socket_path.encode()).hexdigest()[:16]
    runtime_path = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    lock_path = os.path.join(runtime_path, f"tmux-navigator-{key}.lock")
    with open(lock_path, "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
