"""What the inbox has offered: one file per item, in a folder per routine, ~/.local/state/claude-cc/inbox/<routine>/.

The file holds the item as its routine printed it, when it was offered, the sessions by its name the poll found then,
and the session started for it with its name and profile, if one was,
so its window, the session's resume and the next poll all read the same record.
An item with a problem gets a notification instead of a window, and its file records the problem as offered.
Each file is named for its item's key, as cc keeps a keyword file per session name:
the key as a slug cut short, then a hash of the key, so the name never changes for the item and no two items share one.
A damaged file costs at most one item offered once more.
"""

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Offers older than this are forgotten.
KEEP = timedelta(days=30)
SLUG_LENGTH = 60


@dataclass(frozen=True)
class Offer:
    path: Path
    record: dict  # the item as its routine printed it
    offered_at: datetime
    session_id: str = ""  # the session started for it, by the ID it was started with
    profile: str = ""  # the profile it was started with
    sessions: list = field(
        default_factory=list
    )  # past sessions by its name the poll found: id, name, active_at
    session_name: str = (
        ""  # the name the session started under, which a name with a + leaves to the start
    )
    problem: str = ""  # the problem a notification gave instead of a window


def path(offers_path: Path, key: str) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "-", key.lower()).strip("-")[:SLUG_LENGTH]
    digest = hashlib.sha256(key.encode()).hexdigest()[:12]
    return offers_path / f"{slug}-{digest}.json"


def load(offer_path: Path) -> Offer | None:
    """The offer in the file; none, as far as a missing or damaged file says."""
    try:
        raw = json.loads(offer_path.read_text())
        return Offer(
            offer_path,
            dict(raw["item"]),
            datetime.fromisoformat(raw["offered_at"]),
            str(raw.get("session_id") or ""),
            str(raw.get("profile") or ""),
            [dict(found) for found in raw.get("sessions") or []],
            str(raw.get("session_name") or ""),
            str(raw.get("problem") or ""),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def read(offers_path: Path, key: str) -> Offer | None:
    return load(path(offers_path, key))


def write(
    offer_path: Path,
    record: dict,
    offered_at: datetime,
    session_id: str = "",
    profile: str = "",
    sessions: list | None = None,
    session_name: str = "",
    problem: str = "",
) -> None:
    """Written to a file beside it, then moved over it, so a poll stopped halfway never leaves half a file."""
    raw = {
        "item": record,
        "offered_at": offered_at.isoformat(),
        "session_id": session_id,
        "session_name": session_name,
        "profile": profile,
        "sessions": sessions or [],
        "problem": problem,
    }
    offer_path.parent.mkdir(parents=True, exist_ok=True)
    partial = offer_path.with_name(offer_path.name + ".partial")
    partial.write_text(json.dumps(raw, indent=2, ensure_ascii=False) + "\n")
    partial.replace(offer_path)


def every(offers_path: Path) -> list[Offer]:
    found = [load(offer_path) for offer_path in offers_path.glob("*.json")]
    return [offer for offer in found if offer]


def forget_old(offers_path: Path, now: datetime) -> None:
    """Removes the offers older than KEEP, by when their file was last written."""
    for offer_path in offers_path.glob("*.json"):
        try:
            if (
                now - datetime.fromtimestamp(offer_path.stat().st_mtime, timezone.utc)
                > KEEP
            ):
                offer_path.unlink()
        except OSError:
            continue
