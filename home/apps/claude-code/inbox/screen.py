"""What every confirmation screen shares, so a routine's screen draws only what is its own.

A screen runs as the core asks (core.py):
it reads its request on standard input (the item, what the core knows of the session, the profiles,
and the effort cc would start the session with), draws and reads keys on the terminal,
and prints its decision on standard output as one JSON line.
Enter decides to start, with the profile and the effort chosen; q dismisses; Escape does nothing.
The effort's row starts on cc's own level, and a level is passed on only when it was moved off it.
A session that starts anew each time, its name with a +, shows that name, which cc numbers as it starts, and warns of any of its kind still open.

The frame draws as the phone hub's new-session screen does, with the navigator's painter (home/apps/tmux/navigator/draw.py):
a header, the item as a row with its trunk, then the profiles, the efforts and the session's name as its branches,
the key hints at the foot.
A routine's screen fills the body between them;
Markdown goes through rich's renderer, recoloured into the navigator's palette and put on the same canvas cell by cell.
"""

import io
import json
import os
import re
import select
import signal
import sys
import termios
import tty
from dataclasses import dataclass, field
from datetime import datetime

import draw
import links
import new_session
from rich.cells import cell_len
from rich.console import Console
from rich.markdown import Heading, HorizontalRule, Markdown
from rich.rule import Rule
from rich.style import Style
from rich.terminal_theme import MONOKAI
from rich.theme import Theme

RUNNING = "#ffaf00"
# Claude Code's --effort levels, lowest first.
EFFORTS = ["low", "medium", "high", "xhigh", "max"]
STARTED = "#4cb24c"  # the navigator's read Claude dot
START = "\x1b[?1049h\x1b[?25l"
END = "\x1b[0m\x1b[?25h\x1b[?1049l"

THEME = Theme(
    {
        "markdown.h1": Style(color=draw.TERMINAL_FG, bold=True),
        "markdown.h2": Style(color=draw.TEXT, bold=True),
        "markdown.h3": Style(color=draw.TEXT, bold=True),
        "markdown.h4": Style(color=draw.STATUS_FG, bold=True),
        "markdown.h5": Style(color=draw.STATUS_FG, bold=True),
        "markdown.h6": Style(color=draw.STATUS_FG),
        "markdown.paragraph": Style(color=draw.TEXT),
        "markdown.text": Style(color=draw.TEXT),
        "markdown.strong": Style(color=draw.TERMINAL_FG, bold=True),
        "markdown.em": Style(color=draw.TEXT),
        "markdown.code": Style(color="#d7af87", bgcolor="#1c1c1c"),
        "markdown.code_block": Style(color=draw.TEXT, bgcolor="#121212"),
        "markdown.block_quote": Style(color=draw.DIM),
        "markdown.hr": Style(color=draw.DIMMER),
        "markdown.link": Style(color=draw.FOCUSED_TAB_BG),
        "markdown.link_url": Style(color=draw.DIMMER),
        "markdown.item.bullet": Style(color=draw.DIM),
        "markdown.item.number": Style(color=draw.DIM),
        "markdown.table.border": Style(color=draw.DIMMER),
        "markdown.table.header": Style(color=draw.TEXT, bold=True),
    }
)


class LeftHeading(Heading):
    """rich centres headings and boxes the first level; here every level sits on the left, set apart by its shade."""

    def __rich_console__(self, console, options):
        text = self.text
        text.justify = "left"
        yield text


class LineRule(HorizontalRule):
    """rich draws a Markdown rule in hyphens; here it is a line, as the navigator's rules are."""

    def __rich_console__(self, console, options):
        yield Rule(
            style=console.get_style("markdown.hr", default="none"), characters="─"
        )


class PlainMarkdown(Markdown):
    elements = {**Markdown.elements, "heading_open": LeftHeading, "hr": LineRule}


def tidy(body: str) -> str:
    """Markdown as rich reads it best: Unix line ends (GitHub's web editor saves CRLF),
    a <details> block's summary as a line of its own (rich drops HTML, the summary's words with it),
    task boxes as ballot boxes.
    """
    body = body.replace("\r\n", "\n")
    body = re.sub(r"<!--.*?-->", "", body, flags=re.S)
    body = re.sub(r"<summary>\s*(.*?)\s*</summary>", r"\n**▸ \1**\n", body, flags=re.S)
    body = re.sub(r"</?details[^>]*>", "", body)
    body = re.sub(r"^(\s*[-*] )\[ \]", r"\1☐", body, flags=re.M)
    body = re.sub(r"^(\s*[-*] )\[[xX]\]", r"\1☑", body, flags=re.M)
    return body.strip()


def hex_colour(colour, fallback: str) -> str:
    if colour is None or colour.is_default:
        return fallback
    return colour.get_truecolor(MONOKAI).hex


Cell = tuple[str, str, str, bool, str]  # character, foreground, background, bold, link


def markdown_lines(
    body: str, width: int, empty: str = "No description."
) -> list[list[Cell]]:
    """Markdown rendered at width, as rows of cells. A character two cells wide is followed by an empty one,
    which the canvas writes as nothing, so the columns after it stay in place."""
    if not body.strip():
        return [
            [(character, draw.DIM, draw.TERMINAL_BG, False, "") for character in empty]
        ]
    # An output that names its encoding as UTF-8, or rich draws rules and boxes in ASCII.
    sink = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
    console = Console(
        width=width,
        file=sink,
        force_terminal=True,
        color_system="truecolor",
        theme=THEME,
    )
    markdown = PlainMarkdown(tidy(body), code_theme="ansi_dark", hyperlinks=True)
    lines: list[list[Cell]] = []
    for segments in console.render_lines(
        markdown, console.options.update(width=width), pad=False
    ):
        cells: list[Cell] = []
        for segment in segments:
            style = segment.style or Style()
            fg = hex_colour(style.color, draw.TEXT)
            bg = hex_colour(style.bgcolor, draw.TERMINAL_BG)
            for character in segment.text:
                cells.append((character, fg, bg, bool(style.bold), style.link or ""))
                if cell_len(character) == 2:
                    cells.append(("", fg, bg, bool(style.bold), style.link or ""))
        while cells and cells[-1][0] == " " and cells[-1][2] == draw.TERMINAL_BG:
            cells.pop()
        # rich sets blocks apart with a blank line each side; one between them is enough here.
        if cells or (lines and lines[-1]):
            lines.append(cells)
    while lines and not lines[-1]:
        lines.pop()
    return lines


@dataclass
class Screen:
    """The frame of a confirmation screen and its keys. A routine's screen subclasses it and draws its body."""

    request: dict
    profile: int = 0
    effort: int = (
        -1
    )  # in EFFORTS; -1 while cc has not said which level it would start with
    scroll: int = 0
    lines: list = field(
        default_factory=list
    )  # the scrolling part of the body, as markdown_lines makes it
    lines_width: int = 0

    def __post_init__(self):
        if self.default_effort in EFFORTS:
            self.effort = EFFORTS.index(self.default_effort)
        wanted = self.request.get("profile")
        if wanted in self.profiles:
            self.profile = self.profiles.index(wanted)

    @property
    def item(self) -> dict:
        return self.request["item"]

    @property
    def session(self) -> dict:
        return self.request["session"]

    @property
    def profiles(self) -> list[str]:
        return self.request.get("profiles") or []

    @property
    def default_effort(self) -> str:
        """The level cc would start the session with (claude-cc --print-effort), empty when it could not say."""
        return (self.request.get("effort") or {}).get("default") or ""

    @property
    def efforts(self) -> list[str]:
        """The levels the row offers: none without cc's own, as the row could light nothing to start from."""
        return EFFORTS if self.effort >= 0 else []

    @property
    def running(self) -> bool:
        return self.session.get("state") == "running"

    def start_label(self) -> str:
        """What Enter does, in the hints: started when no session has the item's name yet, resumed when one has."""
        return "resume" if self.session.get("state") == "past" else "start"

    def hints(self) -> list[tuple[str, str]]:
        hints = [] if self.running else [("⏎", self.start_label())]
        if len(self.profiles) > 1 and not self.running:
            hints.append(("⇥", "profile"))
        if self.efforts and not self.running:
            hints.append(("← →", "effort"))
        return hints + [("j k", "scroll"), ("q", "dismiss")]

    def scrolling(self, width: int) -> list[list[Cell]]:
        """The body's scrolling part at width, drawn under its fixed rows; none by default."""
        return []

    def draw_body(self, c: draw.Canvas, y: int, width: int) -> int:
        """The body's fixed rows from row y, under the item's row; returns the row after them."""
        c.put(draw.TRUNK_X, y, "│", draw.DIMMER)
        c.put_fitted(
            draw.CONTENT_X,
            y,
            self.item.get("title", ""),
            width,
            draw.TERMINAL_FG,
            bold=True,
        )
        return y + 1

    def draw_item_row(self, c: draw.Canvas, y: int) -> None:
        c.put(draw.TRUNK_X, y, "╷", draw.DIMMER)
        c.put(draw.CONTENT_X, y, self.item.get("key", ""), draw.DIM)

    def paint(self, cols: int, rows: int) -> draw.Canvas:
        c = draw.Canvas(cols, rows, links.load())
        # The window has one pane, so tmux draws no title row above it: the screen draws its own where tmux would.
        heading = self.item.get("heading") or "Inbox"
        draw.draw_rounded_title(c, 0, heading)
        width = cols - draw.CONTENT_X - 1
        self.draw_item_row(c, 2)
        y = self.draw_body(c, 3, width)
        foot = rows - 4
        # The branches end on the row above the hints: the profiles, the efforts when there are any, the session's name.
        branches = foot - (1 if self.efforts else 0)
        y = self.draw_scrolling(c, y, branches, width)
        while y < branches:
            c.put(draw.TRUNK_X, y, "│", draw.DIMMER)
            y += 1
        self.draw_branches(c, branches)
        draw.draw_hints(c, foot + 2, [self.hints()])
        return c

    def draw_scrolling(self, c: draw.Canvas, y: int, foot: int, width: int) -> int:
        if self.lines_width != width:
            self.lines = self.scrolling(width)
            self.lines_width = width
        if not self.lines:
            return y
        room = max(foot - y - 1, 1)
        self.scroll = max(0, min(self.scroll, len(self.lines) - room))
        shown = self.lines[self.scroll : self.scroll + room]
        for line in shown:
            c.put(draw.TRUNK_X, y, "│", draw.DIMMER)
            x = draw.CONTENT_X
            for character, fg, bg, bold, link in line:
                if x >= c.cols - 1:
                    break
                c.cells[y][x] = (character, fg, bg, bold, link, "")
                x += 1
            y += 1
        left = len(self.lines) - self.scroll - len(shown)
        c.put(draw.TRUNK_X, y, "│", draw.DIMMER)
        if left > 0:
            c.put(
                draw.CONTENT_X,
                y,
                f"{draw.ELLIPSIS} {left} more line{'s' if left != 1 else ''}",
                draw.DIMMER,
            )
        return y + 1

    def draw_branches(self, c: draw.Canvas, y: int) -> None:
        c.put(draw.TRUNK_X, y, "├─", draw.DIMMER)
        x = draw.CONTENT_X
        for index, name in enumerate(self.profiles):
            text = f" {name} "
            if index == self.profile:
                x = c.put(
                    x, y, text, draw.FOCUSED_TAB_FG, draw.FOCUSED_TAB_BG, bold=True
                )
            else:
                x = c.put(x, y, text, draw.DIM)
        y += 1
        if self.efforts:
            self.draw_efforts(c, y)
            y += 1
        c.put(draw.TRUNK_X, y, "└─", draw.DIMMER)
        x = c.put(draw.CONTENT_X + 1, y, self.session.get("name", ""), draw.TEXT)
        state = self.session.get("state")
        if state == "new":
            self.draw_still_open(c, x, y)
            return
        if state not in ("running", "past"):
            return
        x = c.put(x, y, "  ", draw.DIM)
        if state == "running":
            x = c.put(x, y, draw.DOT, RUNNING)
            status = f", {self.session['status']}" if self.session.get("status") else ""
            c.put(x, y, f" running in another window{status}", draw.DIM)
        else:
            active = datetime.fromisoformat(self.session["active_at"]).astimezone()
            x = c.put(x, y, draw.DOT, STARTED)
            c.put(x, y, f" started before, last active {active:%-d %b %H:%M}", draw.DIM)

    def draw_efforts(self, c: draw.Canvas, y: int) -> None:
        """Every level, the chosen one lit as the profile is, and cc's own named once the choice has left it."""
        c.put(draw.TRUNK_X, y, "├─", draw.DIMMER)
        x = draw.CONTENT_X
        for index, level in enumerate(self.efforts):
            text = f" {level} "
            if index == self.effort:
                x = c.put(
                    x, y, text, draw.FOCUSED_TAB_FG, draw.FOCUSED_TAB_BG, bold=True
                )
            else:
                x = c.put(x, y, text, draw.DIM)
        if self.efforts[self.effort] != self.default_effort:
            c.put_fitted(
                x, y, f"  {self.default_effort} by default", c.cols - x - 1, draw.DIMMER
            )

    def draw_still_open(self, c: draw.Canvas, x: int, y: int) -> None:
        """A warning after a new session's name of the sessions of its kind still open, which Enter leaves open."""
        still_open = self.session.get("open") or []
        if not still_open:
            return
        first = still_open[0]
        text = first.get("name", "")
        if len(still_open) > 1:
            text += f" and {len(still_open) - 1} more"
        text += " still open"
        if first.get("status") == "idle" and first.get("active_at"):
            since = datetime.fromisoformat(first["active_at"]).astimezone()
            text += f", idle since {since:%-d %b %H:%M}"
        elif first.get("status"):
            text += f", {first['status']}"
        x = c.put(x, y, "  ⚠ ", RUNNING)
        c.put_fitted(x, y, text, c.cols - x - 1, RUNNING)

    def key(self, key: str) -> dict | None:
        """What key does: the decision once there is one, else None."""
        if key == "q":
            return {"decision": "dismiss"}
        if key == new_session.TAB and self.profiles:
            self.profile = (self.profile + 1) % len(self.profiles)
        elif key in ("h", "\x1b[D") and self.efforts:
            self.effort = max(self.effort - 1, 0)
        elif key in ("l", "\x1b[C") and self.efforts:
            self.effort = min(self.effort + 1, len(self.efforts) - 1)
        elif key in ("j", "\x1b[B"):
            self.scroll += 1
        elif key in ("k", "\x1b[A"):
            self.scroll -= 1
        elif key in (" ", "\x1b[6~"):
            self.scroll += 10
        elif key in ("b", "\x1b[5~"):
            self.scroll -= 10
        elif key in new_session.ENTER and not self.running:
            decision = {"decision": "start"}
            if self.profiles:
                decision["profile"] = self.profiles[self.profile]
            if self.efforts and self.efforts[self.effort] != self.default_effort:
                decision["effort"] = self.efforts[self.effort]
            return decision
        return None


def run(screen: Screen) -> dict:
    """Shows the screen on the terminal until a decision.
    Standard output stays the decision's, so the screen draws on /dev/tty and takes its size from there.
    """
    terminal = os.open("/dev/tty", os.O_RDWR)
    saved = termios.tcgetattr(terminal)
    wake_read, wake_write = os.pipe()
    os.set_blocking(wake_write, False)
    signal.set_wakeup_fd(wake_write)
    signal.signal(signal.SIGWINCH, lambda *_: None)
    try:
        tty.setraw(terminal)
        os.write(terminal, START.encode())
        while True:
            size = os.get_terminal_size(terminal)
            os.write(
                terminal,
                ("\x1b[2J" + screen.paint(size.columns, size.lines).to_ansi()).encode(),
            )
            ready, _, _ = select.select([terminal, wake_read], [], [])
            if wake_read in ready:
                os.read(wake_read, 64)
                continue
            for key in new_session.split_keys(
                os.read(terminal, 64).decode(errors="ignore")
            ):
                decision = screen.key(key)
                if decision:
                    return decision
    finally:
        os.write(terminal, END.encode())
        termios.tcsetattr(terminal, termios.TCSADRAIN, saved)
        os.close(terminal)


def main(kind: type[Screen]) -> None:
    """A confirmation screen's whole run: the request on standard input, the decision on standard output."""
    request = json.loads(sys.stdin.read())
    print(json.dumps(run(kind(request))), flush=True)
