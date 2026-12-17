"""The inbox's shared mechanics: one poll of a routine, and the window an item opens in.

A poll runs the routine's command and reads the items it prints (items.py).
An item is offered once nothing has answered it since its revision:
no earlier offer (offers.py), nothing the routine saw (answered_at), no activity of a session by its name (sessions.py).
Nothing is offered while that session runs, or while a window for it is open.
An item whose session name has a + starts a new session each time (names.py), so a session of its kind still open
holds it back no longer, nor does any session's activity answer it: its confirmation screen warns of an open one instead.
Only its own confirmation screen, still showing, holds it back, so a burst of news about the item opens one window,
while another item whose sessions go by the same name, a second pull request of one story, gets a window of its own.
An item with a problem has no session to offer: a notification says what stopped it, once for each revision and problem,
and once the problem has gone the item is offered as any other.
An offer opens a window under the tmux inbox's header (tmux-inbox), named as cc names a session's window,
repository@session[title], and a notification for an item that waits on a confirmation screen.

The window runs `claude-inbox open <offer>`. An item without a confirmation screen starts its session at once.
One with a screen runs it, handing it the item and what the core knows of the session on standard input,
and reads the decision it prints on standard output:
{"decision": "start", "profile": "<profile>"} or {"decision": "dismiss"}.
The screen draws and reads keys on the terminal itself; the core alone starts sessions.
Starting looks for a session by the item's name again: none starts one with the prompt, a past one is resumed,
and a running one leaves nothing to start. A name with a + always starts a new session, and goes to cc as it is:
cc's launcher numbers it as it starts (claude-sessions), so two rounds started side by side never take the same number.
"""

import json
import os
import subprocess
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import items
import names
import new_session
import offers
import sessions


@dataclass(frozen=True)
class Config:
    command: str  # this program
    tools: dict[
        str, str
    ]  # store paths: tmux, direnv, systemd-run, systemd-analyze, systemctl, notification, claude-cc


def load_config(path: Path) -> Config:
    raw = json.loads(path.read_text())
    return Config(command=raw["command"], tools=raw["tools"])


def state_home() -> Path:
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")


def offers_path(routine: str) -> Path:
    return state_home() / "claude-cc" / "inbox" / routine


def keyword(title: str) -> str:
    """The title as a window keyword: one line, its brackets turned round, as a ] ends the keyword."""
    return " ".join(title.replace("[", "(").replace("]", ")").split())


def kind(item: items.Item) -> names.Spec | None:
    """The kind of session a name with a + stands for, whose every offer starts a new one; none for any other name."""
    return names.parse(item.session.name)


def session_name(item: items.Item) -> str:
    """The name the item's sessions go by before any number: sc-4242/finish for sc-4242+finish, else the item's own."""
    spec = kind(item)
    return spec.name if spec else item.session.name


def window_name(item: items.Item) -> str:
    """As cc names a session's window, repository@session[keyword], so cc keeps it and the navigator lists the title."""
    repository = os.path.basename(item.session.checkout.rstrip("/"))
    name = f"{repository}@{session_name(item)}"
    return f"{name}[{keyword(item.title)}]" if keyword(item.title) else name


def save_keyword(item: items.Item) -> None:
    """The keyword cc reads for the session's window when it names one itself (_claude_window_keyword_path).
    As cc saves one (_claude_save_window_keyword), only for a name it does not cut for the window:
    a keyword for sc-4242/finish would land on sc-4242, the story's own windows' keyword.
    """
    name = session_name(item)
    if (
        not keyword(item.title)
        or any(mark in name for mark in sessions.SUFFIX_MARKS)
        or any(character.isspace() for character in name)
    ):
        return
    path = state_home() / "claude-cc" / "keywords" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(keyword(item.title) + "\n")


def answered_at(
    item: items.Item, offered_at: datetime | None, found: list[sessions.Session]
) -> datetime | None:
    """The latest of the offer, what the routine saw, and the activity of the sessions by the item's name.
    A name with a + starts a new session each round, so its sessions answer nothing:
    one busy when the news came may never have seen it, and only the routine's answer and the offer count.
    """
    times = [moment for moment in (offered_at, item.answered_at) if moment]
    if not kind(item):
        times += [session.active_at for session in found]
    return max(times, default=None)


def should_offer(
    item: items.Item,
    offered_at: datetime | None,
    found: list[sessions.Session],
    window_open: bool,
    screen_open: bool = False,
) -> bool:
    """found holds the sessions by the item's name, of its kind for a name with a +;
    window_open says whether a window for them is open, screen_open whether one still shows the confirmation screen.
    """
    if kind(item):
        if screen_open:
            return False
    elif window_open or any(session.live for session in found):
        return False
    answered = answered_at(item, offered_at, found)
    if answered is None:
        return True
    # An item without a revision is offered once.
    return item.revision is not None and item.revision > answered


def open_windows(tmux: str) -> list[tuple[str, str]]:
    """Each pane's window name, and the offer whose confirmation screen the pane shows, which marks it (mark_pane)."""
    result = subprocess.run(
        [tmux, "list-panes", "-a", "-F", "#{window_name}\t#{@inbox-offer}"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return []
    windows = []
    for line in result.stdout.splitlines():
        name, _, offer_path = line.partition("\t")
        windows.append((name, offer_path))
    return windows


def window_open(windows: list[tuple[str, str]], session: str) -> bool:
    """A window named for the session, as window_name or cc name it: <repository>@<session>, a keyword after or not."""
    for name, _ in windows:
        _, at, rest = name.partition("@")
        if at and sessions.same_name(rest.split("[", 1)[0], session):
            return True
    return False


def screen_showing(windows: list[tuple[str, str]], offer_path: Path) -> bool:
    """Whether a pane still shows the confirmation screen of this offer, so of this one item."""
    return any(shown == str(offer_path) for _, shown in windows)


def run_routine(command: list[str]) -> list[tuple[dict, items.Item]]:
    """The items the routine prints. What it writes to standard error goes to the poll's journal as it is;
    a routine that fails or hangs ends the poll with one line saying so."""
    try:
        output = subprocess.run(
            command, check=True, stdout=subprocess.PIPE, text=True, timeout=600
        ).stdout
    except subprocess.CalledProcessError as error:
        sys.exit(
            f"claude-inbox: the routine failed with exit {error.returncode}: {command[0]}"
        )
    except subprocess.TimeoutExpired:
        sys.exit(f"claude-inbox: the routine took longer than 10 minutes: {command[0]}")
    found, rejected = items.parse(output)
    for line in rejected:
        print(f"skipped a line that is no item: {line}", file=sys.stderr)
    return found


def notify(
    config: Config, window_id: str | None, title: str, body: str, link: str = ""
) -> None:
    """A notification whose Window button brings up the window, or with no window, whose click opens the link;
    it waits for the click in a unit of its own."""
    socket = pane = ""
    if window_id:
        found = subprocess.run(
            [
                config.tools["tmux"],
                "display",
                "-p",
                "-t",
                window_id,
                "#{socket_path}\t#{pane_id}",
            ],
            capture_output=True,
            text=True,
        )
        if found.returncode != 0 or "\t" not in found.stdout:
            return
        socket, pane = found.stdout.strip().split("\t")
    subprocess.run(
        [config.tools["systemd-run"], "--user", "--quiet", "--collect", "--no-block"]
        + [
            f"--unit=claude-inbox-notification-{uuid.uuid4()}",
            config.tools["notification"],
        ]
        + [socket, pane, link, title, body],
        check=False,
    )


def notice(config: Config, routine: str, record: dict, item: items.Item) -> None:
    """The item's problem as a notification instead of a window, recorded in its offer so it comes once."""
    offers.write(
        offers.path(offers_path(routine), item.key),
        record,
        datetime.now(timezone.utc),
        problem=item.problem,
    )
    heading = " · ".join(part for part in (item.heading, item.summary) if part)
    notify(
        config,
        None,
        item.title,
        f"{heading}\n{item.problem}" if heading else item.problem,
        item.link,
    )
    print(f"not offered {routine} {item.key}: {item.problem}")


def offer(
    config: Config,
    routine: str,
    record: dict,
    item: items.Item,
    found: list[sessions.Session],
    again: bool,
) -> None:
    """Records the offer, with the past sessions by its name the poll found, every one on its base for a name with a +,
    then opens its window; a window that does not open takes the record back with it."""
    offer_path = offers.path(offers_path(routine), item.key)
    known = [
        {
            "id": session.id,
            "name": session.name,
            "active_at": session.active_at.isoformat(),
        }
        for session in found
        if not session.live
    ]
    offers.write(offer_path, record, datetime.now(timezone.utc), sessions=known)
    try:
        save_keyword(item)
        window_id = subprocess.run(
            ["tmux-inbox", "add", "-n", window_name(item), "-c", item.session.checkout]
            + ["--", config.command, "open", str(offer_path)],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except (subprocess.CalledProcessError, OSError):
        offer_path.unlink(missing_ok=True)
        raise
    if item.confirm:
        heading = f"{item.heading or 'Waiting'}{' again' if again else ''}"
        notify(
            config,
            window_id,
            item.title,
            " · ".join(part for part in (heading, item.summary) if part),
        )
    print(
        f"offered {routine} {item.key} in window {window_id}{' again' if again else ''}: {item.title}"
    )


def covers(item: items.Item, moment: datetime | None) -> bool:
    """Whether something that happened at moment answers the item: an item without a revision is answered by anything."""
    return moment is not None and (item.revision is None or item.revision <= moment)


def poll(config: Config, routine: str, command: list[str]) -> None:
    found_items = run_routine(command)
    folder = offers_path(routine)
    windows = open_windows(config.tools["tmux"])
    claude_path = sessions.claude_path()
    failed = []
    for record, item in found_items:
        previous = offers.read(folder, item.key)
        # A notification of a problem offered nothing, so the item is offered once the problem has gone.
        offered_at = previous.offered_at if previous and not previous.problem else None
        # Only an item no offer and nothing the routine saw has answered is worth the search through the transcripts
        # of its checkout's projects, its worktrees' included.
        if covers(item, answered_at(item, offered_at, [])):
            continue
        # One item that cannot be offered leaves the others to be offered, and the poll fails at its end.
        try:
            if item.problem:
                if not (
                    previous
                    and previous.problem == item.problem
                    and covers(item, previous.offered_at)
                ):
                    notice(config, routine, record, item)
                continue
            spec = kind(item)
            prefix = sessions.project_prefix(item.session.checkout)
            if spec:
                recorded = names.find(claude_path, spec, prefix)
                found = [
                    session
                    for session in recorded
                    if names.number(session.name, spec.name)
                ]
            else:
                recorded = found = sessions.find(
                    claude_path, item.session.name, prefix=prefix
                )
            if not should_offer(
                item,
                offered_at,
                found,
                window_open(windows, session_name(item)),
                screen_showing(windows, offers.path(folder, item.key)),
            ):
                continue
            offer(
                config,
                routine,
                record,
                item,
                recorded,
                # Each offer of a name with a + is a new round, news of its own rather than the same item again.
                again=not spec and bool(offered_at or found or item.answered_at),
            )
        except (subprocess.CalledProcessError, OSError) as error:
            stderr = getattr(error, "stderr", "") or ""
            print(
                f"could not offer {item.key}: {error} {stderr.strip()}", file=sys.stderr
            )
            failed.append(item.key)
    offers.forget_old(folder, datetime.now(timezone.utc))
    print(
        f"{routine}: {len(found_items)} item{'s' if len(found_items) != 1 else ''} from the routine",
        file=sys.stderr,
    )
    if failed:
        sys.exit(
            f"claude-inbox: {len(failed)} item{'s' if len(failed) != 1 else ''} not offered: {', '.join(failed)}"
        )


def notify_instruction(item: items.Item) -> str:
    """For a session nobody starts by hand: only the session knows when its work is done,
    so its prompt asks it for the notification (claude-bubble-notify), which opens the session's output when there is one.
    """
    command = "claude-bubble-notify" + (
        f" --open {item.session.output}" if item.session.output else ""
    )
    return (
        f' When the work is done, run `{command} "<title>" "<summary>"` with a short title and a summary of one or two'
        " lines. If you cannot finish, run it with what stopped you instead."
    )


def session_arguments(
    item: items.Item,
    profile: str | None,
    found: list[sessions.Session],
    session_id: str,
    effort: str | None = None,
) -> list[str] | None:
    """claude-cc's arguments to start or resume the item's session; none while one by its name is running.
    A name with a + starts a new session whatever runs, under the name as it is, which cc numbers.
    A new session starts with session_id, so the item's resume finds it (main.resume).
    An effort chosen on the confirmation screen goes as cc's --effort; without one, cc picks its own.
    """
    spec = kind(item)
    session = None if spec else sessions.latest(found)
    chosen = (["-P", profile] if profile else []) + (
        ["--effort", effort] if effort else []
    )
    if session is None:
        prompt = item.session.prompt + (
            "" if item.confirm else notify_instruction(item)
        )
        return chosen + ["-n", item.session.name, "--session-id", session_id, prompt]
    if session.live:
        return None
    # The name first: cc names the window and checks an .envrc's session-name rule by the first -n or -r.
    return chosen + ["-n", item.session.name, "-r", session.id]


def mark_pane(
    tmux: str, item: items.Item | None, offer_path: Path | None = None
) -> None:
    """Names this pane for the navigator while a confirmation screen shows (home/apps/tmux/navigator/model.py),
    by the item's label, else its key, its icon and its label's tone; none takes the name off, before cc takes the pane over.
    The offer it shows tells a poll the screen still shows that item (open_windows).
    """
    pane = os.environ.get("TMUX_PANE")
    if not pane:
        return
    for option, value in (
        ("@inbox-item", (item.label or item.key) if item else ""),
        ("@inbox-icon", item.icon if item else ""),
        ("@inbox-tone", item.tone if item else ""),
        ("@inbox-offer", str(offer_path) if item and offer_path else ""),
    ):
        arguments = [option, value] if value else ["-u", option]
        subprocess.run([tmux, "set", "-p", "-t", pane, *arguments], capture_output=True)


def screen_session(item: items.Item, found: list[sessions.Session]) -> dict:
    """What the confirmation screen hears of the session: its name, and none, past or running.
    For a name with a + it is new, under the name as cc gets it,
    beside the sessions of its kind still open, which the screen warns of."""
    spec = kind(item)
    if spec:
        return {
            "name": item.session.name,
            "state": "new",
            # The latest first, the one the warning names.
            "open": [
                {
                    "name": session.name,
                    "status": session.status,
                    "active_at": session.active_at.isoformat(),
                }
                for session in sorted(
                    found,
                    key=lambda session: names.number(session.name, spec.name) or 0,
                    reverse=True,
                )
                if session.live and names.number(session.name, spec.name)
            ],
        }
    session = sessions.latest(found)
    if session is None:
        return {"name": item.session.name, "state": "none"}
    return {
        "name": item.session.name,
        "state": "running" if session.live else "past",
        "status": session.status,
        "active_at": session.active_at.isoformat(),
    }


def cc_effort(config: Config) -> str:
    """The effort cc would start a session with, its own answer (claude-cc --print-effort); empty when it cannot say.
    Only its arguments and its model decide that, so the checkout's .envrc is not loaded for it.
    """
    try:
        result = subprocess.run(
            [config.tools["claude-cc"], "--print-effort"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def ask(
    config: Config,
    item: items.Item,
    found: list[sessions.Session],
    offer_path: Path,
) -> dict:
    """Runs the item's confirmation screen and returns its decision; a screen that ends without one fails the window."""
    profiles, default = new_session.read_profiles(
        str(sessions.claude_path() / "profiles")
    )
    request = {
        "item": item.details
        | {"title": item.title, "heading": item.heading, "key": item.key},
        "session": screen_session(item, found) | {"prompt": item.session.prompt},
        "profiles": profiles
        or ([item.session.profile] if item.session.profile else []),
        "profile": (
            item.session.profile
            if item.session.profile in profiles or not profiles
            else default
        ),
    }
    effort = cc_effort(config)
    if effort:
        request["effort"] = {"default": effort}
    mark_pane(config.tools["tmux"], item, offer_path)
    # The name comes off whatever happens to the screen, one that cannot even start included.
    try:
        result = subprocess.run(
            item.confirm, input=json.dumps(request), stdout=subprocess.PIPE, text=True
        )
    finally:
        mark_pane(config.tools["tmux"], None)
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    try:
        decision = json.loads(lines[-1])
        if decision.get("decision") in ("start", "dismiss"):
            return decision
    except (IndexError, ValueError, AttributeError):
        pass
    sys.exit(
        f"claude-inbox: the confirmation screen {item.confirm[0]} ended with no decision (exit {result.returncode})"
    )


def current_sessions(
    config: Config, offer: offers.Offer, item: items.Item
) -> list[sessions.Session]:
    """The sessions by the item's name now, every one on its base for a name with a +,
    without the poll's search through the transcripts:
    the running ones, the past ones the poll found and recorded with the offer,
    and any whose transcript was written since the offer, a session started by hand meanwhile.
    """
    since = offer.offered_at.timestamp() - 60
    spec = kind(item)
    prefix = sessions.project_prefix(item.session.checkout)
    if spec:
        found = names.find(sessions.claude_path(), spec, prefix, since)
    else:
        found = sessions.find(
            sessions.claude_path(), item.session.name, prefix=prefix, since=since
        )
    seen = {session.id for session in found}
    for known in offer.sessions:
        if known.get("id") and known["id"] not in seen:
            found.append(
                sessions.Session(
                    id=known["id"],
                    name=known.get("name", item.session.name),
                    live=False,
                    active_at=datetime.fromisoformat(known["active_at"]),
                )
            )
    return found


def open_offer(config: Config, offer_path: Path) -> None:
    """What an inbox window runs: the item's confirmation screen, if it has one, then its session in this window.
    A session by its name started elsewhere while the screen showed sends the screen back up, now saying so.
    """
    offer = offers.load(offer_path)
    if offer is None:
        sys.exit(f"claude-inbox: no offer in {offer_path}")
    item = items.from_record(offer.record)
    profile = item.session.profile
    effort = None
    session_id = str(uuid.uuid4())
    while True:
        found = current_sessions(config, offer, item)
        if item.confirm:
            decision = ask(config, item, found, offer.path)
            if decision["decision"] == "dismiss":
                return
            profile = decision.get("profile") or profile
            effort = decision.get("effort")
            found = current_sessions(config, offer, item)
        arguments = session_arguments(item, profile, found, session_id, effort)
        if arguments is not None:
            break
        if not item.confirm:
            sys.exit(f"claude-inbox: {item.session.name} is running in another window")
    started = "--session-id" in arguments
    # As the file is now: a poll may have written a newer item or a problem while the screen showed.
    now = offers.load(offer.path) or offer
    offers.write(
        offer.path,
        now.record,
        now.offered_at,
        session_id if started else now.session_id,
        profile or "",
        now.sessions,
        now.problem,
    )
    start(config, item.session.checkout, item.session.output, arguments)


def start(
    config: Config, checkout: str, output: str | None, arguments: list[str]
) -> None:
    """Replaces this process with the session: direnv loads the checkout's .envrc (bubble binds, the session-name rule)
    as a shell does on cd, and claude-cc comes from the window's PATH, as for a session started by hand.
    direnv exec loads the directory's .envrc without going there, so this goes there first.
    """
    if output:
        Path(output).parent.mkdir(parents=True, exist_ok=True)
    direnv = config.tools["direnv"]
    os.chdir(checkout)
    os.execv(direnv, [direnv, "exec", checkout, "claude-cc", *arguments])
