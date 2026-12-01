"""The schedule routine: an entry as an inbox item (items.py) for the slot its timer fired for.

An entry (entries/<entry>.nix) runs at fixed times. Its timer starts a poll, and this prints one item for the run:
keyed <entry>@<stamp>, its session named <prefix><entry>-<stamp>, started at once with no confirmation screen.
systemd sets TRIGGER_UNIT only when the entry's timer started the poll.
A run started by hand takes its start time as its stamp.
A timer's run takes the time of its slot, which lies in the past when the timer catches up after sleep;
a slot further back than the entry's maximum drift prints nothing.
The stamp also fills {{run}} in the output path, and the output fills {{output}} in the prompt.
"""

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

# Without a maximum drift every missed slot runs: the run is named for the latest slot within the last month,
# searched for in growing spans, or for its start when there is none.
SPANS = (60, 3600, 86400, 2678400)
# A run's stamp, local time: a timer's to the minute of its slot, one started by hand to the second.
BY_TIMER = "%Y-%m-%dT%H:%M"
BY_HAND = "%Y-%m-%dT%H:%M:%S"


def utc_slots(listed: str) -> list[int]:
    """The slots systemd-analyze calendar listed, as epochs.
    Outside UTC each slot is followed by an "(in UTC):" line, and those are read.
    In a zone at UTC's offset, such as UTC or GMT, there are none, and the "Next elapse:" and "Iteration #n:" lines
    give the slots at that offset already, under whatever name the zone has.
    """
    lines = [line.strip().partition(": ") for line in listed.splitlines()]
    in_utc = [value for label, _, value in lines if label == "(in UTC)"]
    values = in_utc or [
        value
        for label, _, value in lines
        if label == "Next elapse" or label.startswith("Iter")
    ]
    slots = []
    for value in values:
        # The weekday, the date and the time; the zone's name is left out, as the offset is UTC's.
        moment = " ".join(value.split()[:3])
        slot = datetime.strptime(moment, "%a %Y-%m-%d %H:%M:%S").replace(
            tzinfo=timezone.utc
        )
        slots.append(int(slot.timestamp()))
    return slots


def latest_slot(
    now: int, span: int, expressions: list[str], analyze: str
) -> int | None:
    """The epoch of the latest scheduled slot at or before now and at most span seconds before it."""
    latest = None
    for expression in expressions:
        listed = subprocess.run(
            [
                analyze,
                "calendar",
                f"--base-time=@{now - span}",
                "--iterations=100",
                expression,
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        for moment in utc_slots(listed):
            if moment <= now and (latest is None or moment > latest):
                latest = moment
    return latest


def stamp(entry: dict, now: int, by_timer: bool, analyze: str) -> str | None:
    """The run's stamp in local time (BY_TIMER, BY_HAND); none when the timer's slot lies too far back to run."""
    slot = None
    if by_timer:
        schedule = entry["triggers"]["schedule"]
        drift = schedule.get("maximum-drift-seconds")
        if drift is not None:
            slot = latest_slot(now, drift, schedule["at"], analyze)
            if slot is None:
                return None
        else:
            for span in SPANS:
                slot = latest_slot(now, span, schedule["at"], analyze)
                if slot is not None:
                    break
    if slot is None:
        # A run with no slot, as one started by hand, carries its seconds, so two in one minute stay apart.
        return datetime.fromtimestamp(now).strftime(BY_HAND)
    return datetime.fromtimestamp(slot).strftime(BY_TIMER)


def to_item(entry: dict, run: str) -> dict:
    output = (entry.get("output") or "").replace("{{run}}", run)
    session = entry["session"]
    return {
        "key": f"{entry['name']}@{run}",
        "title": entry.get("title") or entry["name"],
        "revision": datetime.fromisoformat(run).astimezone().isoformat(),
        "label": entry.get("title") or entry["name"],
        "session": {
            "checkout": session["cwd"],
            "name": f"{session['prefix']}{entry['name']}-{run}",
            "prompt": entry["prompt"].replace("{{output}}", output),
            "profile": session.get("profile"),
            "output": output or None,
        },
    }


def main(entry_path: Path, analyze: str) -> None:
    entry = json.loads(entry_path.read_text())
    run = stamp(
        entry,
        int(datetime.now(timezone.utc).timestamp()),
        bool(os.environ.get("TRIGGER_UNIT")),
        analyze,
    )
    if run is None:
        print(
            f"skipped {entry['name']}, its last scheduled time is further back than its maximum drift",
            file=sys.stderr,
        )
        return
    print(json.dumps(to_item(entry, run), ensure_ascii=False))
