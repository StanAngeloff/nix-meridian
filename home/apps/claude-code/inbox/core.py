"""The inbox's shared mechanics: one poll of a routine, and the window an item opens in.

A poll runs the routine's command and reads the items it prints (items.py).
An item is offered once nothing has answered it since its revision:
no earlier offer (offers.py), nothing the routine saw (answered_at), no activity of a session by its name (sessions.py).
Nothing is offered while that session runs, or while a window for it is open.
An offer opens a window under the tmux inbox's header (tmux-inbox), named as cc names a session's window,
repository@session[title], and a notification for an item that waits on a confirmation screen.

The window runs `claude-inbox open <offer>`. An item without a confirmation screen starts its session at once.
One with a screen runs it, handing it the item and what the core knows of the session on standard input,
and reads the decision it prints on standard output:
{"decision": "start", "profile": "<profile>"} or {"decision": "dismiss"}.
The screen draws and reads keys on the terminal itself; the core alone starts sessions.
Starting looks for a session by the item's name again: none starts one with the prompt, a past one is resumed,
and a running one leaves nothing to start.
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
import new_session
import offers
import sessions


@dataclass(frozen=True)
class Config:
    command: str  # this program
    tools: dict[
        str, str
    ]  # store paths: rg, tmux, direnv, systemd-run, systemd-analyze, systemctl, notification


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


def window_name(item: items.Item) -> str:
    """As cc names a session's window, repository@session[keyword], so cc keeps it and the navigator lists the title."""
    repository = os.path.basename(item.session.checkout.rstrip("/"))
    name = f"{repository}@{item.session.name}"
    return f"{name}[{keyword(item.title)}]" if keyword(item.title) else name


def save_keyword(item: items.Item) -> None:
    """The keyword cc reads for the session's window when it names one itself (_claude_window_keyword_path)."""
    if not keyword(item.title):
        return
    session = item.session.name.split()[0]
    for mark in sessions.SUFFIX_MARKS:
        session = session.split(mark)[0]
    # A name that starts with one of the marks keeps nothing cc would look up.
    if not session:
        return
    path = state_home() / "claude-cc" / "keywords" / session
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(keyword(item.title) + "\n")


def answered_at(
    item: items.Item, offered_at: datetime | None, found: list[sessions.Session]
) -> datetime | None:
    times = [moment for moment in (offered_at, item.answered_at) if moment]
    times += [session.active_at for session in found]
    return max(times, default=None)


def should_offer(
    item: items.Item,
    offered_at: datetime | None,
    found: list[sessions.Session],
    window_open: bool,
) -> bool:
    if window_open or any(session.live for session in found):
        return False
    answered = answered_at(item, offered_at, found)
    if answered is None:
        return True
    # An item without a revision is offered once.
    return item.revision is not None and item.revision > answered


def open_windows(tmux: str) -> list[str]:
    result = subprocess.run(
        [tmux, "list-windows", "-a", "-F", "#{window_name}"],
        capture_output=True,
        text=True,
    )
    return result.stdout.splitlines() if result.returncode == 0 else []


def window_open(names: list[str], session: str) -> bool:
    """A window named for the session, as window_name or cc name it: <repository>@<session>, a keyword after or not."""
    for name in names:
        _, at, rest = name.partition("@")
        if at and sessions.same_name(rest.split("[", 1)[0], session):
            return True
    return False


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


def notify(config: Config, window_id: str, title: str, body: str) -> None:
    """A notification whose Window button brings up the window; it waits for the click in a unit of its own."""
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
        + [socket, pane, "", title, body],
        check=False,
    )


def offer(
    config: Config,
    routine: str,
    record: dict,
    item: items.Item,
    found: list[sessions.Session],
    again: bool,
) -> None:
    """Records the offer, with the past sessions by its name the poll found, then opens its window;
    a window that does not open takes the record back with it."""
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


def poll(config: Config, routine: str, command: list[str]) -> None:
    found_items = run_routine(command)
    folder = offers_path(routine)
    names = open_windows(config.tools["tmux"])
    claude_path = sessions.claude_path()
    failed = []
    for record, item in found_items:
        previous = offers.read(folder, item.key)
        offered_at = previous.offered_at if previous else None
        # Only an item no offer and nothing the routine saw has answered is worth the search through the transcripts
        # of its checkout's projects, its worktrees' included.
        known = answered_at(item, offered_at, [])
        if known and (item.revision is None or item.revision <= known):
            continue
        found = sessions.find(
            claude_path,
            item.session.name,
            config.tools["rg"],
            prefix=sessions.project_prefix(item.session.checkout),
        )
        if not should_offer(
            item, offered_at, found, window_open(names, item.session.name)
        ):
            continue
        # One item whose window cannot open leaves the others to be offered, and the poll fails at its end.
        try:
            offer(
                config,
                routine,
                record,
                item,
                found,
                again=bool(offered_at or found or item.answered_at),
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
) -> list[str] | None:
    """claude-cc's arguments to start or resume the item's session; none while one by its name is running."""
    session = sessions.latest(found)
    chosen = ["-P", profile] if profile else []
    if session is None:
        prompt = item.session.prompt + (
            "" if item.confirm else notify_instruction(item)
        )
        return chosen + ["-n", item.session.name, "--session-id", session_id, prompt]
    if session.live:
        return None
    # The name first: cc names the window and checks an .envrc's session-name rule by the first -n or -r.
    return chosen + ["-n", item.session.name, "-r", session.id]


def mark_pane(tmux: str, item: items.Item | None) -> None:
    """Names this pane for the navigator while a confirmation screen shows (home/apps/tmux/navigator/model.py),
    by the item's label and icon; none takes the name off, before cc takes the pane over.
    """
    pane = os.environ.get("TMUX_PANE")
    if not pane:
        return
    for option, value in (
        ("@inbox-item", item.label if item else ""),
        ("@inbox-icon", item.icon if item else ""),
    ):
        arguments = [option, value] if value else ["-u", option]
        subprocess.run([tmux, "set", "-p", "-t", pane, *arguments], capture_output=True)


def ask(config: Config, item: items.Item, found: list[sessions.Session]) -> dict:
    """Runs the item's confirmation screen and returns its decision; a screen that ends without one fails the window."""
    profiles, default = new_session.read_profiles(
        str(sessions.claude_path() / "profiles")
    )
    session = sessions.latest(found)
    request = {
        "item": item.details
        | {"title": item.title, "heading": item.heading, "key": item.key},
        "session": {"name": item.session.name}
        | (
            {
                "state": "running" if session.live else "past",
                "status": session.status,
                "active_at": session.active_at.isoformat(),
            }
            if session
            else {"state": "none"}
        ),
        "profiles": profiles
        or ([item.session.profile] if item.session.profile else []),
        "profile": (
            item.session.profile
            if item.session.profile in profiles or not profiles
            else default
        ),
    }
    mark_pane(config.tools["tmux"], item)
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
    """The sessions by the item's name now, without the poll's search through the transcripts:
    the running ones, the past ones the poll found and recorded with the offer,
    and any whose transcript was written since the offer, a session started by hand meanwhile.
    """
    since = offer.offered_at.timestamp() - 60
    found = sessions.find(
        sessions.claude_path(),
        item.session.name,
        config.tools["rg"],
        prefix=sessions.project_prefix(item.session.checkout),
        since=since,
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
    session_id = str(uuid.uuid4())
    while True:
        found = current_sessions(config, offer, item)
        if item.confirm:
            decision = ask(config, item, found)
            if decision["decision"] == "dismiss":
                return
            profile = decision.get("profile") or profile
            found = current_sessions(config, offer, item)
        arguments = session_arguments(item, profile, found, session_id)
        if arguments is not None:
            break
        if not item.confirm:
            sys.exit(f"claude-inbox: {item.session.name} is running in another window")
    offers.write(
        offer.path,
        offer.record,
        offer.offered_at,
        session_id if "--session-id" in arguments else offer.session_id,
        profile or "",
        offer.sessions,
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
