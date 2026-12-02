"""claude-sessions: the session a name with a + stands for (names.py), for cc's -n and -r.

    claude-sessions next <name+stage> <checkout>    the name the next such session takes, such as sc-4242/finish#3
    claude-sessions resume <name+stage> <checkout>  the latest such session: its ID, a tab, then its name

Both look among the running sessions and the transcripts of the checkout's projects, its worktrees' included.
A name without a + of that kind ends with exit 3 and says nothing, so cc passes it on as it is;
anything else that goes wrong ends with exit 1 and says why.
config.json beside this file carries ripgrep's store path.
"""

import json
import sys
from pathlib import Path

import names
import sessions

CONFIG_PATH = Path(__file__).with_name("config.json")
USAGE = "usage: claude-sessions next|resume <name+stage> <checkout>"
NOT_SUCH_A_NAME = 3


def main() -> None:
    match sys.argv[1:]:
        case [("next" | "resume") as command, text, checkout]:
            pass
        case _:
            sys.exit(USAGE)
    spec = names.parse(text)
    if spec is None:
        sys.exit(NOT_SUCH_A_NAME)
    rg = json.loads(CONFIG_PATH.read_text())["tools"]["rg"]
    found = names.find(
        sessions.claude_path(), spec, rg, sessions.project_prefix(checkout)
    )
    if command == "next":
        print(names.next_name(spec, (session.name for session in found)))
        return
    session = names.to_resume(spec, found)
    if session is None:
        sys.exit(f"claude-sessions: no session {spec.name} to resume in {checkout}")
    if session.live:
        sys.exit(f"claude-sessions: {session.name} is still running")
    print(f"{session.id}\t{session.name}")


if __name__ == "__main__":
    main()
