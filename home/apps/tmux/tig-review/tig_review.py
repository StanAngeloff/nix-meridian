"""Opens tig status in a split beside a pane, on the folder of the last `tig -C <path> status` written in that pane.

Prefix C-f (abilities/tmux.tig.conf) runs it for the pane used last in the window. Claude Code hands over a worktree to
review as such a command, wrapped to its width: the command can break after any word, a long path can break inside itself,
and every line can start with the glowup mod's bar or a quote's border.
"""

import argparse
import itertools
import os
import re
import subprocess

# Drawn at the start or end of a line around the text: the glowup mod's bars, box borders, and quote markers.
LINE_DECORATION = "▌▏│┃║|>"
LEADING = re.compile(rf"^[\s{LINE_DECORATION}]+")
TRAILING = re.compile(rf"[\s{LINE_DECORATION}]+$")

# Wrapped around a word when it is quoted or written as inline code, or after it in a sentence.
QUOTES = "`'\""
PUNCTUATION = ".,;:!?)"

# More words than this between -C and status is prose that mentions the words, not a wrapped path.
MOST_PATH_PIECES = 8

# The pane's shell expands this: tig opens on the first unstaged file, below the staged ones, as prefix C-g does.
TIG_COMMAND = "tig status +$(expr 4 + $(git diff --staged --name-only | wc -l))"

# Marks the split this opens, so pressing again replaces it.
PANE_OPTION = "@tig-review"


def words(text: str) -> list[tuple[str, int]]:
    """Every word of the text without the decoration around it, with the number of the line it is on."""
    found = []
    for number, line in enumerate(text.splitlines()):
        line = TRAILING.sub("", LEADING.sub("", line))
        for word in line.split():
            word = word.strip(QUOTES)
            if word:
                found.append((word, number))
    return found


def is_status(word: str) -> bool:
    return word.rstrip(PUNCTUATION).strip(QUOTES) == "status"


def path_readings(pieces: list[tuple[str, int]]) -> list[str]:
    """The ways the pieces can make one path: a space between pieces on one line, and at each line break either nothing,
    as the path broke inside itself, or a space, as it broke at a space; the readings without spaces come first.
    """
    breaks = [
        line != previous for (_, previous), (_, line) in itertools.pairwise(pieces)
    ]
    choices = [("", " ") if at_line_break else (" ",) for at_line_break in breaks]
    readings = []
    for joins in itertools.product(*choices):
        path = pieces[0][0]
        for join, (piece, _) in zip(joins, pieces[1:]):
            path += join + piece
        readings.append(path)
    return readings


def last_command(text: str) -> list[str] | None:
    """The path readings of the last `tig -C <path> status` in the text, or None when it has none."""
    found = words(text)
    for start in range(len(found) - 3, -1, -1):
        if found[start][0] != "tig" or found[start + 1][0] != "-C":
            continue
        pieces_start = start + 2
        for end in range(
            pieces_start + 1, min(len(found), pieces_start + MOST_PATH_PIECES + 1)
        ):
            if is_status(found[end][0]):
                return path_readings(found[pieces_start:end])
    return None


def folder(readings: list[str], working_directory: str) -> str | None:
    """The first reading that names a folder, read from the working directory when relative."""
    for reading in readings:
        path = os.path.join(working_directory, os.path.expanduser(reading))
        if os.path.isdir(path):
            return os.path.normpath(path)
    return None


def tmux(*arguments: str) -> str:
    return subprocess.run(
        ["tmux", *arguments], capture_output=True, text=True, check=False
    ).stdout


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("window", help="#{window_id}")
    parser.add_argument("pane", help="#{E:@navigator-target-pane}")
    arguments = parser.parse_args()

    # -J joins the lines the terminal wrapped, so only the line breaks the program wrote are left.
    text = tmux("capture-pane", "-p", "-J", "-S", "-", "-t", arguments.pane)
    readings = last_command(text)
    if readings is None:
        tmux(
            "display-message",
            "-t",
            arguments.pane,
            "No tig -C <path> status in this pane",
        )
        return
    working_directory = tmux(
        "display-message", "-p", "-t", arguments.pane, "#{pane_current_path}"
    ).rstrip("\n")
    path = folder(readings, working_directory)
    if path is None:
        tmux(
            "display-message",
            "-t",
            arguments.pane,
            f"tig -C {readings[0]} status: no such folder",
        )
        return

    for pane in tmux(
        "list-panes",
        "-t",
        arguments.window,
        "-f",
        f"#{{{PANE_OPTION}}}",
        "-F",
        "#{pane_id}",
    ).split():
        if pane != arguments.pane:
            tmux("kill-pane", "-t", pane)
    pane = tmux(
        "split-window",
        "-h",
        "-l",
        "45%",
        "-t",
        arguments.pane,
        "-c",
        path,
        "-P",
        "-F",
        "#{pane_id}",
        TIG_COMMAND,
    ).strip()
    if pane:
        tmux("set", "-p", "-t", pane, PANE_OPTION, "1")


if __name__ == "__main__":
    main()
