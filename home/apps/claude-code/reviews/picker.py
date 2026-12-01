"""The picker an inbox window runs for a review request:
the pull request, its description, the cc profile and the session's name.
Enter starts the review in this window, or resumes the session there is;
q dismisses it, closing the window (tmux-inbox closes a window whose command ends well); Escape does nothing.

It draws as the phone hub's new-session screen does, with the navigator's painter (home/apps/tmux/navigator/draw.py):
a header, the pull request as a row with its trunk, the profiles and the session name as its branches,
the key hints at the foot.
The description goes through rich's Markdown renderer, recoloured into the navigator's palette,
and onto the same canvas cell by cell.
An sc- story in the title or the branch links as in the navigator (links.py).
"""

import io
import os
import re
import select
import shutil
import signal
import subprocess
import termios
import tty
from dataclasses import dataclass, field

import draw
import github
import links
import new_session
import poll
import sessions
from rich.cells import cell_len
from rich.console import Console
from rich.markdown import Heading, HorizontalRule, Markdown
from rich.rule import Rule
from rich.style import Style
from rich.terminal_theme import MONOKAI
from rich.theme import Theme

TITLE = "Review requested"
ADDED = "#5faf5f"
REMOVED = "#d75f5f"
RUNNING = "#ffaf00"
STARTED = "#4cb24c"  # the navigator's read Claude dot
# Leaves the alternate screen with the cursor back, before cc takes the window over.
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
    """A description as rich reads it best: Unix line ends (GitHub's web editor saves CRLF),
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


def description_lines(body: str, width: int) -> list[list[Cell]]:
    """The description rendered at width, as rows of cells. A character two cells wide is followed by an empty one,
    which the canvas writes as nothing, so the columns after it stay in place."""
    if not body.strip():
        return [
            [
                (character, draw.DIM, draw.TERMINAL_BG, False, "")
                for character in "No description."
            ]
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
class Launch:
    """What Enter starts: claude-cc's arguments, run through direnv in the checkout."""

    checkout: str
    arguments: list[str]


@dataclass
class Picker:
    config: poll.Config
    reference: str
    profiles: list[str]
    profile: int = 0
    pr: dict | None = None
    error: str = ""
    found: list[sessions.Session] = field(default_factory=list)
    scroll: int = 0
    description: list = field(default_factory=list)
    description_width: int = 0

    @property
    def repository(self) -> str:
        return self.reference.split("#")[0]

    @property
    def number(self) -> int:
        return int(self.reference.split("#")[1])

    @property
    def name(self) -> str:
        return poll.session_name(self.config, self.repository, self.number)

    def launch(self) -> Launch | None:
        """The session to start or resume with the profile chosen; none while one by that name is running elsewhere."""
        session = sessions.latest(self.found)
        profile = ["-P", self.profiles[self.profile]] if self.profiles else []
        if session is None:
            prompt = poll.prompt(self.config, self.repository, self.number)
            arguments = profile + ["-n", self.name, prompt]
        elif session.live:
            return None
        else:
            # The name first: cc names the window and checks an .envrc's session-name rule by the first -n or -r.
            arguments = profile + ["-n", self.name, "-r", session.id]
        return Launch(self.config.repositories[self.repository].checkout, arguments)

    def hints(self) -> list[tuple[str, str]]:
        session = sessions.latest(self.found)
        hints = []
        if self.error:
            hints.append(("⏎", "retry"))
        elif session is None:
            hints.append(("⏎", "start review"))
        elif not session.live:
            hints.append(("⏎", "resume"))
        if len(self.profiles) > 1 and not (session and session.live):
            hints.append(("⇥", "profile"))
        hints += [("j k", "scroll"), ("q", "dismiss")]
        return hints

    def paint(self, cols: int, rows: int) -> draw.Canvas:
        c = draw.Canvas(cols, rows, links.load())
        draw.draw_header(c, 0, type("Title", (), {"name": TITLE})(), draw.NERD_FONT)
        width = cols - draw.CONTENT_X - 1
        y = 2
        x = c.put(draw.TRUNK_X, y, "╷", draw.DIMMER)
        x = c.put(draw.CONTENT_X, y, self.repository + " ", draw.DIM)
        c.put(x, y, f"#{self.number}", draw.TERMINAL_FG, bold=True)
        y += 1
        pr = self.pr
        if pr is None:
            c.put(draw.TRUNK_X, y, "│", draw.DIMMER)
            c.put_fitted(
                draw.CONTENT_X,
                y,
                self.error or "Fetching the pull request…",
                width,
                draw.DIM,
            )
            y += 1
        else:
            y = self.draw_pull_request(c, y, width)
        foot = rows - 4
        if pr is not None:
            y = self.draw_description(c, y, foot, width)
        while y < foot:
            c.put(draw.TRUNK_X, y, "│", draw.DIMMER)
            y += 1
        self.draw_branches(c, foot)
        draw.draw_hints(c, foot + 2, [self.hints()])
        return c

    def draw_pull_request(self, c: draw.Canvas, y: int, width: int) -> int:
        pr = self.pr
        c.put(draw.TRUNK_X, y, "│", draw.DIMMER)
        c.put_fitted(draw.CONTENT_X, y, pr["title"], width, draw.TERMINAL_FG, bold=True)
        y += 1
        c.put(draw.TRUNK_X, y, "│", draw.DIMMER)
        opened = github.timestamp(pr["createdAt"]).astimezone()
        x = c.put(
            draw.CONTENT_X,
            y,
            f"@{(pr.get('author') or {}).get('login', '')}",
            draw.STATUS_FG,
        )
        x = c.put(x, y, f" · {opened:%-d %b %H:%M} · ", draw.DIM)
        x = c.put(x, y, f"+{pr['additions']}", ADDED)
        x = c.put(x, y, " ", draw.DIM)
        x = c.put(x, y, f"−{pr['deletions']}", REMOVED)
        files = pr["changedFiles"]
        x = c.put(x, y, f" · {files} file{'s' if files != 1 else ''} · ", draw.DIM)
        c.put_fitted(
            x, y, f"{pr['headRefName']} → {pr['baseRefName']}", c.cols - x - 1, draw.DIM
        )
        y += 1
        c.put(draw.TRUNK_X, y, "│", draw.DIMMER)
        url = pr["url"]
        c.put(
            draw.CONTENT_X,
            y,
            draw.fit(url, width),
            draw.DIM,
            urls=[url] * len(url),
            underline=draw.DIMMER,
        )
        y += 1
        c.put(draw.TRUNK_X, y, "│", draw.DIMMER)
        return y + 1

    def draw_description(self, c: draw.Canvas, y: int, foot: int, width: int) -> int:
        if self.description_width != width:
            self.description = description_lines(self.pr.get("body") or "", width)
            self.description_width = width
        room = max(foot - y - 1, 1)
        self.scroll = max(0, min(self.scroll, len(self.description) - room))
        shown = self.description[self.scroll : self.scroll + room]
        for line in shown:
            c.put(draw.TRUNK_X, y, "│", draw.DIMMER)
            x = draw.CONTENT_X
            for character, fg, bg, bold, link in line:
                if x >= c.cols - 1:
                    break
                c.cells[y][x] = (character, fg, bg, bold, link, "")
                x += 1
            y += 1
        left = len(self.description) - self.scroll - len(shown)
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
        c.put(draw.TRUNK_X, y, "└─", draw.DIMMER)
        x = c.put(draw.CONTENT_X + 1, y, self.name, draw.TEXT)
        session = sessions.latest(self.found)
        if session is None:
            return
        x = c.put(x, y, "  ", draw.DIM)
        if session.live:
            x = c.put(x, y, draw.DOT, RUNNING)
            state = f", {session.status}" if session.status else ""
            c.put(x, y, f" running in another window{state}", draw.DIM)
        else:
            x = c.put(x, y, draw.DOT, STARTED)
            c.put(
                x,
                y,
                f" started before, last active {session.active_at.astimezone():%-d %b %H:%M}",
                draw.DIM,
            )

    def key(self, key: str) -> Launch | bool:
        """What key does: a Launch to start, False once dismissed, else True to go on."""
        if key == "q":
            return False
        if key == new_session.TAB and self.profiles:
            self.profile = (self.profile + 1) % len(self.profiles)
        elif key in ("j", "\x1b[B"):
            self.scroll += 1
        elif key in ("k", "\x1b[A"):
            self.scroll -= 1
        elif key in (" ", "\x1b[6~"):
            self.scroll += 10
        elif key in ("b", "\x1b[5~"):
            self.scroll -= 10
        elif key in new_session.ENTER:
            if self.pr is None:
                self.load()
                return True
            # Looked up again, for a session started by hand since the window opened.
            self.found = sessions.find(
                sessions.claude_path(), self.name, self.config.tools["rg"]
            )
            return self.launch() or True
        return True

    def load(self) -> None:
        try:
            self.pr = github.view("gh", self.reference)
            self.error = ""
        except (subprocess.SubprocessError, OSError, ValueError) as error:
            stderr = getattr(error, "stderr", "") or str(error)
            self.error = f"Could not fetch {self.reference}: {stderr.strip().splitlines()[-1] if stderr.strip() else error}"
        self.description_width = 0


def run(picker: Picker) -> Launch | None:
    screen = os.open("/dev/tty", os.O_RDWR)
    saved = termios.tcgetattr(screen)
    wake_read, wake_write = os.pipe()
    os.set_blocking(wake_write, False)
    signal.set_wakeup_fd(wake_write)
    signal.signal(signal.SIGWINCH, lambda *_: None)
    try:
        tty.setraw(screen)
        os.write(screen, START.encode())
        while True:
            size = shutil.get_terminal_size()
            os.write(
                screen,
                ("\x1b[2J" + picker.paint(size.columns, size.lines).to_ansi()).encode(),
            )
            ready, _, _ = select.select([screen, wake_read], [], [])
            if wake_read in ready:
                os.read(wake_read, 64)
                continue
            for key in new_session.split_keys(
                os.read(screen, 64).decode(errors="ignore")
            ):
                outcome = picker.key(key)
                if outcome is False:
                    return None
                if isinstance(outcome, Launch):
                    return outcome
    finally:
        os.write(screen, END.encode())
        termios.tcsetattr(screen, termios.TCSADRAIN, saved)
        os.close(screen)


def mark_pane(tmux: str, reference: str) -> None:
    """Names this pane for the navigator, which draws a pane carrying @review-request as the request's picker
    (home/apps/tmux/navigator/model.py); an empty reference takes the name off, before cc takes the pane over.
    """
    pane = os.environ.get("TMUX_PANE")
    if not pane:
        return
    option = ["@review-request", reference] if reference else ["-u", "@review-request"]
    subprocess.run([tmux, "set", "-p", "-t", pane, *option], capture_output=True)


def main(config: poll.Config, reference: str) -> None:
    mark_pane(config.tools["tmux"], reference)
    profiles, default = new_session.read_profiles(
        str(sessions.claude_path() / "profiles")
    )
    # With no profile to be found, the configured one still goes to cc: a session without -P holds up switching profiles.
    wanted = config.repositories[reference.split("#")[0]].profile
    picker = Picker(config, reference, profiles or ([wanted] if wanted else []))
    if wanted in profiles:
        picker.profile = profiles.index(wanted)
    elif default in profiles:
        picker.profile = profiles.index(default)
    picker.found = sessions.find(
        sessions.claude_path(), picker.name, config.tools["rg"]
    )
    picker.load()
    launch = run(picker)
    if launch is None:
        return
    mark_pane(config.tools["tmux"], "")
    # direnv loads the checkout's .envrc (bubble binds, the session-name rule) as a shell does on cd;
    # claude-cc comes from the window's PATH, as for a session started by hand.
    # direnv exec loads the directory's .envrc without going there, and a picker opened by hand may be anywhere.
    direnv = config.tools["direnv"]
    os.chdir(launch.checkout)
    os.execv(direnv, [direnv, "exec", launch.checkout, "claude-cc", *launch.arguments])
