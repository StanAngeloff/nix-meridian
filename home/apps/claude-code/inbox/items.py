"""What a routine hands the inbox: one item per thing that wants attention, a JSON object on a line of its standard output.

    {"key": "acme/webapp#123",              the item's identity within its routine, the same from one poll to the next
     "title": "Speed up the export",        the window's keyword and the notification's title
     "session": {"checkout": "/srv/code/webapp", "name": "x-review-pr-123",
                 "prompt": "/review-pr acme/webapp#123", "profile": "work", "output": null},
     "revision": "2026-12-01T10:04:43Z",    optional: a newer revision is offered again, as a review asked for again
     "answered_at": "2026-12-01T10:30:00Z", optional: when the routine saw the item taken up, as a 👀 on a pull request
     "heading": "Review requested",         optional: the confirmation screen's header and the notification's first words
     "summary": "acme/webapp#123 · @alice", optional: the rest of the notification's body
     "label": "review request #123",        optional: the pane's name in the navigator while the screen shows
     "icon": "pull-request",                optional: the pane's icon there, a name the navigator knows
     "tone": "good",                        optional: how the label's words read there: good, mixed or bad, else grey
     "confirm": ["claude-inbox", "screen", "github-reviews"],
                                            optional: the confirmation screen; without one the session starts at once
     "problem": "No journal for sc-4242",   optional: why there is no session to offer; a notification says so instead
     "link": "https://…/pull/123",          optional: the page a notification about the item opens
     "details": {…}}                        optional: whatever the confirmation screen draws, untouched by the core

A session's output is a file the session is asked to write, opened when its notification is clicked.
A session name with a + names a new session each time the item is offered (claude-sessions' names.py):
sc-4242+finish starts sc-4242/finish, then sc-4242/finish#2 and on, where any other name resumes its one session.
"""

import json
from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class Session:
    checkout: str
    name: str
    prompt: str
    profile: str | None = None
    output: str | None = None


@dataclass(frozen=True)
class Item:
    key: str
    title: str
    session: Session
    revision: datetime | None = None
    answered_at: datetime | None = None
    heading: str = ""
    summary: str = ""
    label: str = ""
    icon: str = ""
    tone: str = ""
    confirm: list[str] | None = None
    problem: str = ""
    link: str = ""
    details: dict = field(default_factory=dict)


def timestamp(text: str | None) -> datetime | None:
    """An ISO time; one without a zone is taken as local time, so every time compares with every other."""
    if not text:
        return None
    moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.astimezone()


def from_record(record: dict) -> Item:
    """The item a routine's JSON object describes. A field missing or of the wrong kind raises ValueError."""
    try:
        session = record["session"]
        item = Item(
            key=str(record["key"]),
            title=str(record["title"]),
            session=Session(
                checkout=str(session["checkout"]),
                name=str(session["name"]),
                prompt=str(session["prompt"]),
                profile=session.get("profile") or None,
                output=session.get("output") or None,
            ),
            revision=timestamp(record.get("revision")),
            answered_at=timestamp(record.get("answered_at")),
            heading=str(record.get("heading") or ""),
            summary=str(record.get("summary") or ""),
            label=str(record.get("label") or ""),
            icon=str(record.get("icon") or ""),
            tone=str(record.get("tone") or ""),
            confirm=(
                [str(part) for part in record["confirm"]]
                if record.get("confirm")
                else None
            ),
            problem=str(record.get("problem") or ""),
            link=str(record.get("link") or ""),
            details=dict(record.get("details") or {}),
        )
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError(f"not an inbox item: {error!r}") from error
    if (
        not item.key
        or not item.session.name.strip()
        or not item.session.checkout.startswith("/")
    ):
        raise ValueError(
            "not an inbox item: it needs a key, a session name and an absolute checkout"
        )
    return item


def parse(text: str) -> tuple[list[tuple[dict, Item]], list[str]]:
    """A routine's output as items, each beside the object it came from, and the lines that were not items."""
    found, rejected = [], []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
            found.append((record, from_record(record)))
        except ValueError as error:
            rejected.append(f"{error}: {line[:200]}")
    return found, rejected
