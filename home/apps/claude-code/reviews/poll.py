"""One poll: an inbox window for each review request nothing has answered yet, and a notification saying so.

A request is answered once anything after it shows the pull request was taken up:
this poller offered it already (a window that may have been dismissed since),
a session by its name was active, or Stan put 👀 on its description.
A session running right now answers any request.
A newer request, such as the author asking again after a review, is offered again,
and the picker then resumes the session there is.
A window still open for the same session is not doubled.

Each offer is a file of its own in ~/.local/state/claude-cc/reviews/offers/,
as each job run has a directory and each session name a keyword file,
so a damaged file costs at most one pull request offered once more.
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import github
import sessions

# Offers older than this are forgotten.
KEEP = timedelta(days=30)
# An offer file's name: the pull request's owner/name#number made a slug of this length at most, then a hash of it.
SLUG_LENGTH = 60


@dataclass(frozen=True)
class Repository:
    """One watched repository, as its entry declares it (./entries)."""

    checkout: str  # the checkout the review starts in
    session: str  # the session name, {{number}} standing for the pull request's
    prompt: str  # {{repository}} and {{number}} stand for the pull request's
    profile: str | None  # the cc profile the picker starts on, or the default one


@dataclass(frozen=True)
class Config:
    # The watched repositories by owner/name.
    repositories: dict[str, Repository]
    # This program, which an inbox window runs as `command pick <reference>`.
    command: str
    # Store paths: rg, tmux, direnv, systemd-run, notification.
    tools: dict[str, str]


def load_config(path: Path) -> Config:
    raw = json.loads(path.read_text())
    return Config(
        repositories={
            name: Repository(**entry) for name, entry in raw["repositories"].items()
        },
        command=raw["command"],
        tools=raw["tools"],
    )


def fill(template: str, repository: str, number: int) -> str:
    """{{repository}} and {{number}} filled in, as the jobs fill {{output}} and {{run}}; other text stays as written."""
    return template.replace("{{repository}}", repository).replace(
        "{{number}}", str(number)
    )


def session_name(config: Config, repository: str, number: int) -> str:
    return fill(config.repositories[repository].session, repository, number)


def prompt(config: Config, repository: str, number: int) -> str:
    return fill(config.repositories[repository].prompt, repository, number)


def keyword(title: str) -> str:
    """The title as a window keyword: one line, its brackets turned round, as a ] ends the keyword."""
    return " ".join(title.replace("[", "(").replace("]", ")").split())


def window_name(config: Config, pr: github.PullRequest) -> str:
    """As cc names a session's window, repository@session[keyword], so cc keeps it and the navigator lists the title."""
    repository = os.path.basename(
        config.repositories[pr.repository].checkout.rstrip("/")
    )
    return f"{repository}@{session_name(config, pr.repository, pr.number)}[{keyword(pr.title)}]"


def answered_at(
    pr: github.PullRequest, offered_at: datetime | None, found: list[sessions.Session]
) -> datetime | None:
    times = [moment for moment in (offered_at, pr.eyes_at) if moment]
    times += [session.active_at for session in found]
    return max(times, default=None)


def should_offer(
    pr: github.PullRequest,
    offered_at: datetime | None,
    found: list[sessions.Session],
    window_open: bool,
) -> bool:
    if window_open or any(session.live for session in found):
        return False
    answered = answered_at(pr, offered_at, found)
    return answered is None or pr.requested_at > answered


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


def offer_path(offers_path: Path, reference: str) -> Path:
    """The file of a pull request's offer: its reference as a slug, cut short, then a hash of the reference,
    so the name stays the same for the pull request and two references never share one.
    """
    slug = re.sub(r"[^a-z0-9]+", "-", reference.lower()).strip("-")[:SLUG_LENGTH]
    digest = hashlib.sha256(reference.encode()).hexdigest()[:12]
    return offers_path / f"{slug}-{digest}.json"


def read_offer(offers_path: Path, reference: str) -> datetime | None:
    """When the pull request was last offered; never, as far as a missing or damaged file says."""
    try:
        record = json.loads(offer_path(offers_path, reference).read_text())
        return datetime.fromisoformat(record["offered_at"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def write_offer(offers_path: Path, pr: github.PullRequest, moment: datetime) -> None:
    """Written to a file beside it, then moved over it, so a poll stopped halfway never leaves half a file."""
    path = offer_path(offers_path, pr.reference)
    record = {
        "reference": pr.reference,
        "title": pr.title,
        "offered_at": moment.isoformat(),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    partial.write_text(json.dumps(record, indent=2) + "\n")
    partial.replace(path)


def forget_old_offers(offers_path: Path, now: datetime) -> None:
    """Removes the offers older than KEEP, by when the file was last written."""
    for path in offers_path.glob("*.json"):
        try:
            if now - datetime.fromtimestamp(path.stat().st_mtime, timezone.utc) > KEEP:
                path.unlink()
        except OSError:
            continue


def save_keyword(state_home: Path, session: str, title: str) -> None:
    """The keyword cc reads for the session's window when it names one itself (_claude_window_keyword_path)."""
    path = state_home / "claude-cc" / "keywords" / session
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(keyword(title) + "\n")


def offer(
    config: Config, pr: github.PullRequest, again: bool, state_home: Path
) -> None:
    session = session_name(config, pr.repository, pr.number)
    save_keyword(state_home, session, pr.title)
    window_id = subprocess.run(
        [
            "tmux-inbox",
            "add",
            "-n",
            window_name(config, pr),
            "-c",
            config.repositories[pr.repository].checkout,
        ]
        + ["--", config.command, "pick", pr.reference],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    socket, pane = (
        subprocess.run(
            [
                config.tools["tmux"],
                "display",
                "-p",
                "-t",
                window_id,
                "#{socket_path}\t#{pane_id}",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        .stdout.strip()
        .split("\t")
    )
    body = f"{'Review requested again' if again else 'Review requested'} · {pr.reference} · @{pr.author}"
    # The notification waits for its click in a unit of its own (claude-bubble-notification), so the poll ends now.
    subprocess.run(
        [config.tools["systemd-run"], "--user", "--quiet", "--collect", "--no-block"]
        + [
            f"--unit=claude-reviews-notification-{uuid.uuid4()}",
            config.tools["notification"],
        ]
        + [socket, pane, "", pr.title, body],
        check=False,
    )
    print(
        f"offered {pr.reference} in window {window_id}{' again' if again else ''}: {pr.title}"
    )


def poll(config: Config) -> None:
    state_home = Path(
        os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    )
    offers_path = state_home / "claude-cc" / "reviews" / "offers"
    claude_path = sessions.claude_path()
    pulls = github.fetch("gh", list(config.repositories))
    names = open_windows(config.tools["tmux"])
    for pr in pulls:
        if pr.repository not in config.repositories:
            continue
        session = session_name(config, pr.repository, pr.number)
        offered_at = read_offer(offers_path, pr.reference)
        # Only a request no offer and no 👀 has answered is worth the search through every transcript.
        known = answered_at(pr, offered_at, [])
        if known and pr.requested_at <= known:
            continue
        found = sessions.find(claude_path, session, config.tools["rg"])
        if not should_offer(pr, offered_at, found, window_open(names, session)):
            continue
        offer(
            config,
            pr,
            again=bool(offered_at or found or pr.eyes_at),
            state_home=state_home,
        )
        write_offer(offers_path, pr, datetime.now(timezone.utc))
    forget_old_offers(offers_path, datetime.now(timezone.utc))
    print(
        f"{len(pulls)} review request{'s' if len(pulls) != 1 else ''} waiting",
        file=sys.stderr,
    )
