"""Session names that number themselves: a name with a + stands for the next session of its kind, or the latest one.

The part before the + is the base, such as a story's sc-4242; a stage may follow the +, a word that starts with a letter.
sc-4242+finish starts sc-4242/finish, then sc-4242/finish#2, #3 and on, each the number after the highest in use.
sc-4242+ starts the story's next session without a stage, sc-4242#n:
the first one counts every session of the story so far, so after sc-4242/start it is sc-4242#2, and after that #3.
A + followed by a digit is part of the name, as in sc-5150+5151 for a journal of two stories.
Resuming takes the session of that kind with the highest number, of several by one name the one active last.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import sessions

STAGE = r"[A-Za-z][A-Za-z0-9_-]*"
SPEC = re.compile(rf"(?P<base>.*[^+\s])\+(?P<stage>{STAGE})?")


@dataclass(frozen=True)
class Spec:
    base: str
    stage: str = ""

    @property
    def name(self) -> str:
        """The name the sessions of this kind share before their number: sc-4242/finish, or the base alone."""
        return f"{self.base}/{self.stage}" if self.stage else self.base


def parse(text: str) -> Spec | None:
    """The kind of session a name with a + stands for; none for any other name."""
    match = SPEC.fullmatch(text)
    return Spec(match["base"], match["stage"] or "") if match else None


def number(name: str, kind: str) -> int | None:
    """A session's number within its kind: 1 for the name alone, n for name#n, none for a name of another kind."""
    if name == kind:
        return 1
    match = re.fullmatch(re.escape(kind) + r"#([0-9]+)", name)
    return int(match[1]) if match else None


def on_base(name: str, base: str) -> bool:
    """A name as this scheme gives them: the base, a stage after a slash or not, a number after a # or not."""
    return re.fullmatch(re.escape(base) + rf"(/{STAGE})?(#[0-9]+)?", name) is not None


def next_name(spec: Spec, names: Iterable[str]) -> str:
    """The name the next session of the kind takes, among the names of the sessions on its base so far."""
    names = set(names)
    numbers = [found for found in (number(name, spec.name) for name in names) if found]
    if numbers:
        following = max(numbers) + 1
    elif spec.stage:
        following = 1
    else:
        following = len({name for name in names if on_base(name, spec.base)}) + 1
    return spec.name if following == 1 else f"{spec.name}#{following}"


def to_resume(spec: Spec, found: Iterable[sessions.Session]) -> sessions.Session | None:
    """The session of the kind with the highest number; of several by that name, the one active last."""
    numbered = [(number(session.name, spec.name), session) for session in found]
    numbered = [(found, session) for found, session in numbered if found]
    if not numbered:
        return None
    return max(numbered, key=lambda pair: (pair[0], pair[1].active_at))[1]


def find(
    claude_path: Path, spec: Spec, rg: str, prefix: str, since: float | None = None
) -> list[sessions.Session]:
    """The sessions on the spec's base, running or past, as sessions.find finds them (prefix and since as there),
    by the names this scheme gives."""
    return [
        session
        for session in sessions.find(claude_path, spec.base, rg, prefix, since)
        if on_base(session.name, spec.base)
    ]
