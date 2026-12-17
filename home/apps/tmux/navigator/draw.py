"""Drawing the navigator: every session as a header, every window as a line, its panes as a tree below it,
and a section header as a band across the column."""

import colorsys
import json
from dataclasses import dataclass
from pathlib import Path

import links
from model import Branch, Pane, Session, Window, current_pane

# Colours, from home/apps/tmux/tmux.conf, PALETTE.md and the Ghostty palette.
TERMINAL_BG = "#000000"
TERMINAL_FG = "#ffffff"
STATUS_FG = "#9e9e9e"  # colour247, unfocused tab text
FOCUSED_TAB_BG = "#00afff"  # colour39, the anchor
FOCUSED_TAB_FG = "#000000"
# Pane borders, pane-border-style and pane-active-border-style in tmux.conf.
BORDER = "#444444"  # colour238
BORDER_ACTIVE = "#a8a8a8"  # colour248
FOCUSED_TAB_DIM = "#00557c"  # secondary text and lines on the cyan of the open window
FOCUSED_TAB_HERE = "#003852"  # the line of the pane you are in: the same hue, lightness 24% down to 16%
SESSION_FG = "#d0d0d0"  # colour252, as in status-left
SESSION_BG = "#808080"  # colour244
DIM = "#6c6c6c"  # colour242
DIMMER = "#4e4e4e"  # colour239
CURSOR_BG = "#262626"  # colour235
# The cursor's bar on the open window, where cyan would vanish.
CURSOR_ON_CYAN = "#ffffff"
LIFTED_BG = "#3a3a3a"  # colour237, a window being dragged
TEXT = "#bcbcbc"  # colour250
# The session's trunk through a section header's band, fainter than beside a window.
SECTION_TRUNK = "#3a3a3a"

# Traffic-light dots: shade 500 on the dark bar, shade 600 on the cyan tab (PALETTE.md).
DOT_ON_DARK = {
    "blocked": "#ff0000",
    "working": "#ff9300",
    "unread": "#00ff00",
    "read": "#4cb24c",
}
DOT_ON_CYAN = {
    "blocked": "#cc0000",
    "working": "#cc7500",
    "unread": "#00cc00",
    "read": "#3d8e3d",
}

# An inbox item's label, its words before the number tinted by how they read (Pane.inbox_tone): approved good,
# commented mixed, changes requested bad. The dots' hues, faint on the dark list, hsl(hue, 20%, 45%),
# so the words stay near the grey around them; dark on the cyan of the open window, hsl(hue, 100%, 25%).
TONE_ON_DARK = {
    "good": "#5c8a5c",
    "mixed": "#8a775c",
    "bad": "#8a5c5c",
}
TONE_ON_CYAN = {
    "good": "#008000",
    "mixed": "#804a00",
    "bad": "#800000",
}

POWERLINE_ARROW = "\ue0b0"
DOT = "●"
TICK = "✓"  # a branch that ended (agents.py), in the read shade, for the linger time
CROSS = "✗"  # one that was stopped instead, in the blocked shade, for the same time
WATCHING = "◎"  # a monitor while it runs, in its label's grey: it waits for events rather than working
TIMER = "\u25f7"  # ◷, a timer while it runs, in its label's grey: it waits for its time to come
MOON = "\U000f0594"  # nf-md-weather_night, a pane that sleeps deeply (agents.deep_sleep), in NIGHT
NIGHT = "#5f87af"  # colour67, a muted night blue
NIGHT_TEXT = "#87a5c3"  # its hue, lighter: the time a deeply sleeping pane wakes
RECURRING = "\u21bb"  # ↻, a recurring cron job while it is scheduled, in its label's grey, before its next fire
# Most agent rows an expanded workflow shows (Space); a last row counts the rest.
WORKFLOW_ROWS = 20
ELLIPSIS = "…"

# Nerd Font icons for panes without Claude Code, keyed by #{pane_current_command}.
# Every one is in BerkeleyMono Nerd Font Mono; tmux gives these private-use glyphs one cell, as the font does.
SHELL_ICON = "\uf489"
GIT_ICON = "\ue702"
VIM_ICON = "\ue62b"
TEXT_ICON = "\uf15c"
PROGRAM_ICONS = {
    "zsh": SHELL_ICON,
    "bash": SHELL_ICON,
    "sh": SHELL_ICON,
    "fish": SHELL_ICON,
    "nvim": "\uf36f",
    "vim": VIM_ICON,
    "vi": VIM_ICON,
    "tig": GIT_ICON,
    "git": GIT_ICON,
    "lazygit": GIT_ICON,
    "ssh": "\uf233",
    "mosh-client": "\uf233",
    "python": "\ue73c",
    "python3": "\ue73c",
    "node": "\ue718",
    "bun": "\ue718",
    "htop": "\uf080",
    "btop": "\uf080",
    "top": "\uf080",
    "journalctl": TEXT_ICON,
    "less": TEXT_ICON,
    "tail": TEXT_ICON,
    "ov": TEXT_ICON,
    "man": "\uf02d",
}
OTHER_ICON = "\uf013"
REPOSITORY_ICON = (
    "\uf401"  # nf-oct-repo, before a window's repository at the right edge
)
# A window's title keeps at least this many cells; its repository gives way first, and goes when even this is short.
TITLE_MIN_WIDTH = 10
# Icons by Pane.role: a ticket for the issue board, one cell wide like the rest, where an emoji ticket would take
# two cells in tmux (U+1F3AB) or possibly in Ghostty (U+1F39F, which tmux counts as one); tmux's own for a nested tmux;
# an inbox tray (nf-fa-inbox) for an inbox item's confirmation screen whose icon name INBOX_ICONS does not know.
ROLE_ICONS = {"issues": "\uf145", "tmux": "\uebc8", "inbox": "\uf01c"}
# Icons by the name an inbox item gives its pane (@inbox-icon): a pull request (nf-oct-git_pull_request).
INBOX_ICONS = {"pull-request": "\uf407"}


@dataclass(frozen=True)
class Glyphs:
    """The glyphs the rows draw besides text: a Nerd Font's (NERD_FONT), or PLAIN where the terminal has none."""

    arrow: str  # after a session's name
    programs: dict[str, str]  # a pane's icon by #{pane_current_command}
    other: str  # the icon of any other program
    roles: dict[str, str]  # a pane's icon by Pane.role, ahead of its program's
    repository: str  # before a window's repository
    moon: str  # instead of the dot of a pane that sleeps deeply


# Icons by program name from tmux-nerd-font-window-name, written beside the navigator by package.nix,
# for the programs PROGRAM_ICONS does not name; run from the source tree, there is none.
FALLBACK_ICONS_PATH = Path(__file__).with_name("program-icons.json")


def nerd_font_3(glyph: object) -> bool:
    """Whether a glyph is one character in the ranges a Nerd Font 3 draws.
    U+F534 to U+F8FF are left out: Nerd Fonts 3 emptied them when it moved Material Design to U+F0001 on,
    and the table still has a few glyphs from before that move, which the font no longer has.
    """
    if not isinstance(glyph, str) or len(glyph) != 1:
        return False
    codepoint = ord(glyph)
    return 0xE000 <= codepoint <= 0xF533 or 0xF0000 <= codepoint <= 0xFFFFD


def nerd_font_glyphs(fallback_path: Path = FALLBACK_ICONS_PATH) -> Glyphs:
    """The Nerd Font's glyphs, with the fallback table's icons for the programs PROGRAM_ICONS does not name."""
    try:
        table = json.loads(fallback_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        table = {}
    fallback = {
        name: glyph
        for name, glyph in (table.items() if isinstance(table, dict) else [])
        if nerd_font_3(glyph)
    }
    return Glyphs(
        POWERLINE_ARROW,
        fallback | PROGRAM_ICONS,
        OTHER_ICON,
        ROLE_ICONS,
        REPOSITORY_ICON,
        MOON,
    )


NERD_FONT = nerd_font_glyphs()
# For the phone hub, as Termux has no Nerd Font: the session's patch ends square, every pane without Claude Code gets
# a hollow dot (its command is named beside it), and @ comes before the repository, as in the names cc gives windows.
PLAIN = Glyphs("", {}, "○", {}, "@", "\u263e")  # ☾

# Columns of a window's rows: the cursor's bar, the window number, the session's trunk, then the content.
INDEX_X = 1
TRUNK_X = 3
CONTENT_X = 5


@dataclass
class View:
    open_window: str  # the window the navigator sits in, drawn cyan
    cursor: str  # the window under the cursor
    # The cursor shows only while the navigator has focus.
    focused: bool
    # A window being dragged, drawn raised in the place it would drop into.
    dragging: str = ""
    # The key hints, shown while the navigator has focus once ? has asked for them.
    help: bool = False
    glyphs: Glyphs = NERD_FONT
    # Windows whose workflows list their agents, one row each, rather than a count (Space).
    expanded: frozenset[str] = frozenset()
    # The pane under the cursor while the cursor's window has its panes grouped (g): its rows are marked, not the window's.
    cursor_pane: str = ""
    # Border cells before each session's header: TITLE_LEAD in the navigator, whose top row tmux may draw (pane.py);
    # none in the phone hub's list.
    title_lead: int = 0
    # The glyphs that round off each end of a session's name, as HEADER_CAPS in the navigator;
    # without them the name is padded and ends in the glyphs' arrow.
    header_caps: tuple[str, str] = ()


class Canvas:
    """A grid of cells, each (character, foreground, background, bold, link URL, underline colour), written out as
    ANSI. An underline goes out in its own colour (SGR 58); a terminal without one draws it in the foreground colour.
    """

    def __init__(self, cols: int, rows: int, rules: list[links.Rule] = ()):
        self.cols, self.rows = cols, rows
        self.rules = rules  # what put_fitted links (links.py)
        blank = (" ", TERMINAL_FG, TERMINAL_BG, False, "", "")
        self.cells = [[blank] * cols for _ in range(rows)]
        # What a click on each row opens: (window ID, pane ID), the pane empty on a window's own row.
        self.targets: dict[int, tuple[str, str]] = {}

    def put(
        self, x, y, text, fg, bg=TERMINAL_BG, bold=False, urls=(), underline=""
    ) -> int:
        """Writes text at (x, y), clipped to the canvas; returns the column after it. urls are the links of the
        first characters, as many as it has.
        """
        if 0 <= y < self.rows:
            for i, character in enumerate(text):
                if 0 <= x < self.cols:
                    url = urls[i] if i < len(urls) else ""
                    self.cells[y][x] = (character, fg, bg, bold, url, underline)
                x += 1
        return x

    def put_fitted(self, x, y, text, width, fg, bg=TERMINAL_BG, bold=False) -> int:
        """Writes text cut to width (fit), linked as the whole text is, so a cut issue still opens the one it named;
        the ellipsis links nothing."""
        shown = fit(text, width)
        urls = links.urls(text, self.rules)[: len(shown)]
        if shown != text:
            urls = urls[:-1]
        return self.put(x, y, shown, fg, bg, bold, urls)

    def fill(self, x, y, width, bg) -> None:
        self.put(x, y, " " * width, TERMINAL_FG, bg)

    def text(self, y: int) -> str:
        return "".join(cell[0] for cell in self.cells[y])

    def take_first_row(self) -> list[tuple]:
        """Removes the top row and returns its cells; the rows below move up one, and so do their targets."""
        first = self.cells.pop(0)
        self.rows -= 1
        self.targets = {row - 1: target for row, target in self.targets.items() if row}
        return first

    def to_ansi(self) -> str:
        out = []
        previous = None
        link = ""
        for y, row in enumerate(self.cells):
            out.append(f"\x1b[{y + 1};1H")
            for character, fg, bg, bold, url, underline in row:
                if url != link:
                    link = url
                    out.append(hyperlink(url))
                if (fg, bg, bold, underline) != previous:
                    previous = (fg, bg, bold, underline)
                    out.append("\x1b[0m" + ("\x1b[1m" if bold else ""))
                    if underline:
                        out.append("\x1b[4m" + sgr(underline, 58))
                    out.append(sgr(fg, 38) + sgr(bg, 48))
                out.append(character)
        if link:
            out.append(hyperlink(""))
        out.append("\x1b[0m")
        return "".join(out)


def sgr(colour: str, base: int) -> str:
    # The terminal's own colours draw as default (SGR 39 and 49), so Ghostty's background opacity still applies.
    if (base, colour) in ((38, TERMINAL_FG), (48, TERMINAL_BG)):
        return f"\x1b[{base + 1}m"
    red, green, blue = (int(colour[i : i + 2], 16) for i in (1, 3, 5))
    return f"\x1b[{base};2;{red};{green};{blue}m"


def hyperlink(url: str) -> str:
    """Starts a link to url (OSC 8), which runs on through cursor moves and SGR resets; an empty url ends it."""
    return f"\x1b]8;;{url}\x1b\\"


def fit(text: str, width: int) -> str:
    if width <= 0:
        return ""
    return text if len(text) <= width else text[: width - 1] + ELLIPSIS


def icon(pane: Pane, on_cyan: bool, glyphs: Glyphs = NERD_FONT) -> tuple[str, str]:
    """A Claude pane's traffic-light dot, or the icon of the program running in the pane."""
    if pane.state:
        return DOT, (DOT_ON_CYAN if on_cyan else DOT_ON_DARK)[pane.state]
    # An inbox item's own icon, where the glyphs have role icons at all (the phone hub's plain set has none).
    named = (
        INBOX_ICONS.get(pane.inbox_icon, "")
        if pane.role == "inbox" and glyphs.roles
        else ""
    )
    glyph = (
        named
        or glyphs.roles.get(pane.role)
        or glyphs.programs.get(pane.command, glyphs.other)
    )
    return glyph, FOCUSED_TAB_DIM if on_cyan else STATUS_FG


class RowPainter:
    """Paints the rows of one window: cyan when it is the open window, grey under the cursor.

    While its panes are being grouped, grouped_pane says which rows these are: the pane under the cursor's, cyan,
    or the rest of the window's, grey under the cursor wherever the window is.
    """

    def __init__(
        self, c: Canvas, view: View, window: Window, grouped_pane: bool | None = None
    ):
        self.c = c
        self.glyphs = view.glyphs
        lifted = window.id == view.dragging
        self.on_cyan = window.id == view.open_window and not lifted
        self.under_cursor = lifted or (view.focused and window.id == view.cursor)
        if grouped_pane is not None:
            self.on_cyan, self.under_cursor = grouped_pane, True
        if self.on_cyan:
            self.bg = FOCUSED_TAB_BG
        elif lifted:
            self.bg = LIFTED_BG
        else:
            self.bg = CURSOR_BG if self.under_cursor else TERMINAL_BG
        self.trunk_fg = FOCUSED_TAB_DIM if self.on_cyan else DIMMER
        self.secondary_fg = FOCUSED_TAB_DIM if self.on_cyan else DIM

    def start(self, y: int, trunk: str, index: str = "") -> None:
        """Starts a row with its piece of the session's trunk, the line between numbers and names."""
        self.c.fill(0, y, self.c.cols, self.bg)
        if self.under_cursor:
            bar = CURSOR_ON_CYAN if self.on_cyan else FOCUSED_TAB_BG
            self.c.put(0, y, "▌", bar, self.bg)
        if index:
            fg = FOCUSED_TAB_FG if self.on_cyan else STATUS_FG
            self.c.put(INDEX_X, y, f"{index:>2}", fg, self.bg)
        self.c.put(TRUNK_X, y, trunk, self.trunk_fg, self.bg)

    def name(self, x: int, y: int, text: str, right: str = "") -> None:
        """The window's title from x, and right, dimmed, against the right edge when there is room for both."""
        if self.on_cyan:
            fg = FOCUSED_TAB_FG
        else:
            fg = TEXT if self.under_cursor else STATUS_FG
        bold = self.on_cyan or self.under_cursor
        width = self.c.cols - x - 1
        right_width = min(len(right), width - TITLE_MIN_WIDTH - 1) if right else 0
        if right_width >= len(self.glyphs.repository) + 4:
            shown_width = len(fit(right, right_width))
            title_width = width - shown_width - 1
            self.c.put_fitted(
                self.c.cols - 1 - shown_width,
                y,
                right,
                right_width,
                self.secondary_fg,
                self.bg,
            )
        else:
            title_width = width
        self.c.put_fitted(x, y, text, title_width, fg, self.bg, bold)

    def section(self, y: int, trunk: str, title: str, colour: str) -> None:
        """A section header's row: a band across the column, the session's trunk through it, fainter,
        and the title in bold where window titles start, in the section's colours (SectionColours).
        Under the cursor, the band takes its lighter shade; open, it is the row's own cyan with a black title.
        """
        colours = section_colours(colour)
        if self.on_cyan or self.bg == LIFTED_BG:
            bg = self.bg
        else:
            bg = colours.band_under_cursor if self.under_cursor else colours.band
        self.c.fill(0, y, self.c.cols, bg)
        if self.under_cursor:
            bar = CURSOR_ON_CYAN if self.on_cyan else FOCUSED_TAB_BG
            self.c.put(0, y, "▌", bar, bg)
        trunk_fg = SECTION_TRUNK if bg == colours.band else self.trunk_fg
        self.c.put(TRUNK_X, y, trunk, trunk_fg, bg)
        fg = FOCUSED_TAB_FG if self.on_cyan else colours.title
        width = self.c.cols - CONTENT_X - 1
        self.c.put_fitted(CONTENT_X, y, title, width, fg, bg, bold=True)

    def secondary(self, x: int, y: int, text: str, here: bool = False) -> None:
        """Secondary text from x; here marks the pane you are in, a shade darker where the row is cyan."""
        width = self.c.cols - x - 1
        fg = FOCUSED_TAB_HERE if here and self.on_cyan else self.secondary_fg
        self.c.put_fitted(x, y, text, width, fg, self.bg)

    def tone(self, x: int, y: int, label: str, tone: str) -> None:
        """Tints the words of an inbox item's label drawn from x, those before its number, approved of approved #77,
        by how they read; a label cut short keeps its ellipsis grey."""
        tones = TONE_ON_CYAN if self.on_cyan else TONE_ON_DARK
        if tone not in tones or not 0 <= y < self.c.rows:
            return
        words = label.rpartition(" #")[0] or label
        row = self.c.cells[y]
        for column in range(x, min(x + len(words), self.c.cols)):
            if row[column][0] == ELLIPSIS:
                break
            row[column] = (row[column][0], tones[tone], *row[column][2:])

    def name_given(self, x: int, y: int, label: str, name: str) -> None:
        """Lightens the name prefix T gave a Claude Code pane, at the end of its label drawn from x,
        a shade above the title Claude gives it; a label cut short keeps its ellipsis as it was.
        """
        if not name or not label.endswith(name) or not 0 <= y < self.c.rows:
            return
        fg = FOCUSED_TAB_FG if self.on_cyan else STATUS_FG
        row = self.c.cells[y]
        end = min(x + len(label), self.c.cols - 1)
        for column in range(x + len(label) - len(name), end):
            if row[column][0] == ELLIPSIS:
                break
            row[column] = (row[column][0], fg, *row[column][2:])

    def asleep(self, x: int, y: int, pane: Pane, here: bool, wake: str) -> None:
        """A pane that sleeps deeply: a moon instead of its dot, its label a shade dimmer,
        and, when given and there is room, when it wakes against the right edge.
        """
        night = self.secondary_fg if self.on_cyan else NIGHT
        self.c.put(x, y, self.glyphs.moon, night, self.bg)
        x += 2
        width = self.c.cols - x - 1
        if wake and width - len(wake) - 1 >= TITLE_MIN_WIDTH:
            width -= len(wake) + 1
            wake_fg = self.secondary_fg if self.on_cyan else NIGHT_TEXT
            self.c.put(self.c.cols - 1 - len(wake), y, wake, wake_fg, self.bg)
        if self.on_cyan:
            fg = FOCUSED_TAB_HERE if here else self.secondary_fg
        else:
            fg = DIMMER
        self.c.put_fitted(x, y, pane.label, width, fg, self.bg)

    def icon(self, x: int, y: int, pane: Pane) -> None:
        glyph, fg = icon(pane, self.on_cyan, self.glyphs)
        self.c.put(x, y, glyph, fg, self.bg)

    def branch(self, x: int, y: int, branch: Branch) -> None:
        """A branch's dot (in the blocked shade while its prompt waits, a running monitor's WATCHING, a timer's TIMER, a recurring job's RECURRING,
        its tick once ended, its cross once stopped) at x,
        its label after it, and a workflow's progress against the right edge when there is room for both.
        """
        if branch.kind != "more":
            dots = DOT_ON_CYAN if self.on_cyan else DOT_ON_DARK
            if branch.running and branch.kind == "monitor":
                glyph, fg = WATCHING, self.secondary_fg
            elif branch.running and branch.kind == "timer":
                glyph, fg = TIMER, self.secondary_fg
            elif branch.running and branch.kind == "recurring":
                glyph, fg = RECURRING, self.secondary_fg
            elif branch.running:
                glyph, fg = DOT, dots["blocked" if branch.blocked else "working"]
            elif branch.stopped:
                glyph, fg = CROSS, dots["blocked"]
            else:
                glyph, fg = TICK, dots["read"]
            self.c.put(x, y, glyph, fg, self.bg)
        x += 2
        width = self.c.cols - x - 1
        detail = branch.detail
        # A workflow's name matters more than its phase: when both do not fit, only its count stays.
        if len(branch.label) + 1 + len(detail) > width:
            detail = detail.rpartition(" ")[2]
        if detail and width - len(detail) - 1 >= TITLE_MIN_WIDTH:
            width -= len(detail) + 1
            self.c.put(
                self.c.cols - 1 - len(detail), y, detail, self.secondary_fg, self.bg
            )
        self.c.put_fitted(x, y, branch.label, width, self.secondary_fg, self.bg)


@dataclass
class Line:
    """A row of the list: how to draw it, the window it belongs to, so scrolling keeps a window whole, and the
    pane it shows, if any."""

    draw: object
    window_id: str = ""
    pane_id: str = ""


def list_lines(c: Canvas, view: View, sessions: list[Session]) -> list[Line]:
    lines: list[Line] = []
    for s, session in enumerate(sessions):
        if s:
            lines.append(Line(lambda y: None))
        lines.append(
            Line(
                lambda y, session=session, s=s: draw_header(
                    c,
                    y,
                    session,
                    view.glyphs,
                    view.title_lead,
                    view.header_caps,
                    title=bool(view.title_lead) and not s,
                    focused=view.focused,
                )
            )
        )
        for w, window in enumerate(session.windows):
            # A section header first in its session has the session's own header right above it instead.
            if window.section and w:
                line = section_colours(window.section_colour).line
                lines.append(
                    Line(lambda y, line=line: draw_divider(c, y, line), window.id)
                )
            lines += window_lines(c, view, window, w == len(session.windows) - 1)
    return lines


def window_lines(c: Canvas, view: View, window: Window, last: bool) -> list[Line]:
    """The window's name, then one tree line per pane, each followed by its branches (agents.py);
    the window line has no icon, as state belongs to panes. A group's panes hang off a fork on its first pane's line.
    A row of a pane's branch opens that pane. In the open window, the pane you are in has its line a shade darker.

    While its panes are being grouped, the window shows grey under the cursor and the pane under it cyan.

    A section header's line is a band with its title and no number (RowPainter.section), its panes below it;
    an empty one, whose only pane is a zsh in the home directory, is the band alone.
    """
    panes = [] if window.section_empty else window.panes
    grouping = view.focused and any(p.id == view.cursor_pane for p in panes)
    row = RowPainter(c, view, window, grouped_pane=False if grouping else None)
    marked = RowPainter(c, view, window, grouped_pane=True) if grouping else row
    here = current_pane(window) if window.id == view.open_window else None

    def name_line(y, trunk):
        if window.section:
            row.section(y, trunk, window.section, window.section_colour)
            return
        row.start(y, trunk, str(window.index))
        repository = (
            f"{view.glyphs.repository} {window.repository}" if window.repository else ""
        )
        row.name(CONTENT_X, y, window.title, repository)

    drawers = [(name_line, "")]
    expanded = window.id in view.expanded
    for p, pane in enumerate(panes):
        painter = marked if pane.id == view.cursor_pane else row
        grouped = pane.group != 0
        first = grouped and (p == 0 or panes[p - 1].group != pane.group)
        last_of_group = grouped and (
            p == len(panes) - 1 or panes[p + 1].group != pane.group
        )
        # Whether the window's line runs on past this pane, or past its group: something comes after either.
        item_end = p
        while (
            grouped
            and item_end + 1 < len(panes)
            and panes[item_end + 1].group == pane.group
        ):
            item_end += 1
        more = item_end < len(panes) - 1
        # The guides a branch row carries for the lines it crosses, and the column its own tree starts in.
        guides_before = [(CONTENT_X, more)]
        if grouped:
            guides_before.append((CONTENT_X + 2, not last_of_group))
        base = CONTENT_X + (4 if grouped else 3)

        def pane_line(
            y,
            trunk,
            painter=painter,
            pane=pane,
            grouped=grouped,
            first=first,
            last_of_group=last_of_group,
            more=more,
            base=base,
            expanded=expanded,
        ):
            painter.start(y, trunk)
            fg, bg = painter.trunk_fg, painter.bg
            if not grouped:
                painter.c.put(CONTENT_X, y, "├─" if more else "└─", fg, bg)
            elif first:
                painter.c.put(CONTENT_X, y, "├─┬" if more else "└─┬", fg, bg)
            else:
                if more:
                    painter.c.put(CONTENT_X, y, "│", fg, bg)
                painter.c.put(CONTENT_X + 2, y, "└" if last_of_group else "├", fg, bg)
            if pane.asleep:
                wake = "" if expanded else pane.asleep
                painter.asleep(base, y, pane, pane is here, wake)
                return
            painter.icon(base, y, pane)
            painter.secondary(base + 2, y, pane.label, pane is here)
            if pane.role == "inbox":
                painter.tone(base + 2, y, pane.label, pane.inbox_tone)
            if pane.state:
                painter.name_given(base + 2, y, pane.label, pane.name)

        drawers.append((pane_line, pane.id))
        # A deeply sleeping pane's timers fold into its line, until Space expands the window.
        branches = [] if pane.asleep and not expanded else pane.branches
        for guides, last_branch, branch in branch_rows(branches, expanded):

            def branch_line(
                y,
                trunk,
                guides=guides,
                last_branch=last_branch,
                branch=branch,
                painter=painter,
                guides_before=guides_before,
                base=base,
            ):
                painter.start(y, trunk)
                # Guides: the window's line and the group's down to what comes after, then one per level above this branch.
                for x, line in guides_before:
                    if line:
                        painter.c.put(x, y, "│", painter.trunk_fg, painter.bg)
                for level, line in enumerate(guides):
                    if line:
                        painter.c.put(
                            base + 3 * level, y, "│", painter.trunk_fg, painter.bg
                        )
                x = base + 3 * len(guides)
                painter.c.put(
                    x, y, "└─" if last_branch else "├─", painter.trunk_fg, painter.bg
                )
                painter.branch(x + 3, y, branch)

            drawers.append((branch_line, pane.id))
    # The trunk stops at mid-row on the session's last row, level with the last branch beside it.
    lines = []
    for index, (drawer, pane_id) in enumerate(drawers):
        trunk = "╵" if last and index == len(drawers) - 1 else "│"
        lines.append(
            Line(
                lambda y, drawer=drawer, trunk=trunk: drawer(y, trunk),
                window.id,
                pane_id,
            )
        )
    return lines


def branch_rows(
    branches: list[Branch], expanded: bool, guides: tuple[bool, ...] = ()
) -> list[tuple[tuple[bool, ...], bool, Branch]]:
    """Each branch in tree order, with a guide per level above it (whether a sibling follows there) and whether it is
    the last of its own siblings. A workflow lists its agents only when expanded, at most WORKFLOW_ROWS of them.
    """
    rows = []
    for index, branch in enumerate(branches):
        last = index == len(branches) - 1
        rows.append((guides, last, branch))
        children = branch.children
        if branch.kind == "workflow":
            children = children if expanded else []
            if len(children) > WORKFLOW_ROWS:
                hidden = len(children) - WORKFLOW_ROWS + 1
                more = Branch("more", "", f"{ELLIPSIS} {hidden} more", False)
                children = children[: WORKFLOW_ROWS - 1] + [more]
        rows += branch_rows(children, expanded, guides + (not last,))
    return rows


@dataclass(frozen=True)
class SectionColours:
    """A section header's colours: grey (GREY_SECTION), or the shades of one hue (hue_colours)."""

    title: str  # the title, bright
    line: str  # the divider above the band, dim
    band: str  # the band, dark
    band_under_cursor: str  # the band under the cursor, a shade lighter


# The band in the shade of the status bar's widget patches, and the cursor's own grey over it.
GREY_SECTION = SectionColours(TEXT, DIMMER, "#161616", CURSOR_BG)


# The colours Space steps a section through after grey, in the rainbow's order, each a hue (hue_colours).
SECTION_HUES = {
    "red": 0,
    "amber": 35,
    "yellow": 55,
    "green": 120,
    "blue": 220,
    "purple": 270,
}


def section_colours(colour: str) -> SectionColours:
    """A section header's colours by its colour's name; grey for no name, or one not in SECTION_HUES."""
    return hue_colours(SECTION_HUES[colour]) if colour in SECTION_HUES else GREY_SECTION


def next_section_colour(colour: str) -> str:
    """The colour after this one as Space steps through them: grey, then each of SECTION_HUES, then grey again."""
    names = ["", *SECTION_HUES]
    return names[(names.index(colour) + 1) % len(names) if colour in names else 1]


def hue_colours(hue: int) -> SectionColours:
    """A section header's colours in one hue, from a bright title down to a band only just off black."""
    return SectionColours(
        hsl(hue, 70, 72), hsl(hue, 35, 32), hsl(hue, 35, 11), hsl(hue, 35, 18)
    )


def hsl(hue: int, saturation: int, lightness: int) -> str:
    red, green, blue = colorsys.hls_to_rgb(hue / 360, lightness / 100, saturation / 100)
    return "#{:02x}{:02x}{:02x}".format(*(round(c * 255) for c in (red, green, blue)))


def draw_divider(c: Canvas, y: int, line: str) -> None:
    """The row above a section header's band: blank and underlined across in the section's line colour,
    a thin line near its foot, which the session's trunk crosses in its own grey.
    The blanks carry the line's colour too, for a terminal that draws an underline in the foreground colour.
    """
    c.put(0, y, " " * c.cols, line, underline=line)
    c.put(TRUNK_X, y, "│", DIMMER, underline=line)


# The columns tmux draws of a pane's border before the pane's title, as screen-redraw.c starts the title 2 past the pane's left.
# The navigator starts each session's header after as many of its own (View.title_lead),
# so the first header reads the same whether the navigator draws it or hands it to tmux as its border title (border_title).
TITLE_LEAD = 2
# Nerd Font's left and right half circles (U+E0B6, U+E0B4), which the navigator rounds a session's name off with.
HEADER_CAPS = ("\ue0b6", "\ue0b4")


def draw_header(
    c: Canvas,
    y: int,
    session: Session,
    glyphs: Glyphs,
    lead: int = 0,
    caps: tuple[str, str] = (),
    title: bool = False,
    focused: bool = False,
) -> None:
    """A session's header. As the navigator's title, its first header, which tmux draws in the pane's top border
    once the window has a title row, it reads like a pane's: its rule the border's colour, bright while the navigator
    has focus, when the badge turns cyan, as the focused pane's title tab does.
    """
    rule = (BORDER_ACTIVE if focused else BORDER) if title else DIMMER
    badge_fg, badge_bg = (
        (FOCUSED_TAB_FG, FOCUSED_TAB_BG)
        if title and focused
        else (SESSION_FG, SESSION_BG)
    )
    c.put(0, y, "─" * lead, rule)
    if caps:
        x = c.put(lead, y, caps[0], badge_bg)
        x = c.put(x, y, session.name, badge_fg, badge_bg, bold=True)
        x = c.put(x, y, caps[1], badge_bg)
        c.put(x, y, "─" * (c.cols - x), rule)
        return
    x = c.put(lead, y, f" {session.name} ", SESSION_FG, SESSION_BG, bold=True)
    x = c.put(x, y, glyphs.arrow, SESSION_BG)
    c.put(x + 1, y, "─" * (c.cols - x - 1), DIMMER)


def draw_rounded_title(c: Canvas, y: int, text: str) -> None:
    """A title drawn where tmux draws a pane's in its top border, for a screen whose window has no title row:
    the border's lead, the text on grey rounded off as a session's name is (HEADER_CAPS), then the border.
    Not a pane's title tab, whose half blocks it would be taken for.
    """
    left, right = HEADER_CAPS
    c.put(0, y, "─" * TITLE_LEAD, BORDER)
    x = c.put(TITLE_LEAD, y, left, SESSION_BG)
    x = c.put_fitted(x, y, text, max(1, c.cols - x - 2), SESSION_FG, SESSION_BG)
    x = c.put(x, y, right, SESSION_BG)
    c.put(x, y, "─" * (c.cols - x), BORDER)


def border_title(cells: list[tuple]) -> str:
    """A row of the canvas as a title tmux draws in the pane's top border, in tmux style markup:
    what follows the border's own lead, without the rule or blanks at its end, as tmux draws its border on from there.
    """
    cells = cells[TITLE_LEAD:]
    while cells and cells[-1][0] in "─ " and cells[-1][2] == TERMINAL_BG:
        cells.pop()
    out, previous = [], None
    for character, fg, bg, bold, *_ in cells:
        if (fg, bg, bold) != previous:
            previous = (fg, bg, bold)
            background = "default" if bg == TERMINAL_BG else bg
            out.append(
                f"#[default]#[fg={fg}]#[bg={background}]" + ("#[bold]" if bold else "")
            )
        out.append("##" if character == "#" else character)
    return "".join(out) + ("#[default]" if out else "")


HINTS = [
    [("j k", "move"), ("⏎", "open"), ("⇥", "pane"), ("?", "hide")],
    [("⇧↑ ⇧↓", "reorder"), ("1-9", "jump")],
    [("space", "expand, colour"), ("g", "group")],
]
# While a window's panes are grouped (g), always: the keys differ, and they say which mode the navigator is in.
GROUP_HINTS = [
    [("j k", "pane"), ("h l", "group"), ("J K", "move")],
    [("⏎", "open"), ("g q", "done")],
]


def draw_hints(c: Canvas, y: int, lines: list[list[tuple[str, str]]]) -> None:
    c.put(0, y, "─" * c.cols, DIMMER)
    for row, hints in enumerate(lines, 1):
        x = 1
        for key, label in hints:
            x = c.put(x, y + row, key, TEXT, bold=True)
            x = c.put(x, y + row, f" {label}  ", DIM)


def draw(
    sessions: list[Session],
    view: View,
    cols: int,
    rows: int,
    rules: list[links.Rule] = (),
    hints: list[list[tuple[str, str]]] | None = None,
) -> Canvas:
    """The list, with the key hints at the foot: HINTS once ? has asked for them, or hints, always, when given."""
    c = Canvas(cols, rows, rules)
    if hints is None:
        hints = HINTS if view.focused and view.help else []
    footer_rows = 1 + len(hints) if hints else 0
    list_rows = rows - footer_rows
    lines = list_lines(c, view, sessions)

    # Scroll so the window under the cursor, or the open one, stays in view whole.
    anchor = view.cursor if view.focused else view.open_window
    anchor_rows = [i for i, line in enumerate(lines) if line.window_id == anchor]
    top = 0
    if len(lines) > list_rows and anchor_rows:
        top = max(0, min(anchor_rows[-1] - list_rows + 2, anchor_rows[0] - 1))
        top = min(top, len(lines) - list_rows + 1)
    for row, line in enumerate(lines[top : top + list_rows]):
        line.draw(row)
        if line.window_id:
            c.targets[row] = (line.window_id, line.pane_id)
    hidden_below = max(0, len(lines) - top - list_rows)
    # A marker row takes the place of the line drawn there, so it counts that line too.
    if top:
        c.fill(0, 0, cols, TERMINAL_BG)
        c.put(cols - 12, 0, f"↑ {top + 1} more", DIM)
        c.targets.pop(0, None)
    if hidden_below:
        c.fill(0, list_rows - 1, cols, TERMINAL_BG)
        c.put(cols - 12, list_rows - 1, f"↓ {hidden_below + 1} more", DIM)
        c.targets.pop(list_rows - 1, None)
    if footer_rows:
        draw_hints(c, list_rows, hints)
    return c
