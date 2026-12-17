"""claude-inbox: what wants Stan's attention, offered in the tmux inbox (home/apps/tmux/inbox) by the routines that find it.

    claude-inbox run <routine>                         poll a routine now instead of waiting for its timer
    claude-inbox resume <routine> [<key>]              reopen an item's session in this terminal, the latest item's by default
    claude-inbox poll <routine> <command…>             one poll: the routine's command prints items (core.py), run by its timer
    claude-inbox open <offer>                          what an inbox window runs: the item's confirmation screen, then its session
    claude-inbox routine schedule <entry.json>         the schedule routine (routines/schedule/schedule.py)
    claude-inbox routine github-reviews <repos.json>   the github-reviews routine (routines/github-reviews)
    claude-inbox routine github-feedback <repos.json>  the github-feedback routine (routines/github-feedback)
    claude-inbox screen github-reviews                 the github-reviews' confirmation screen
    claude-inbox screen github-feedback                the github-feedback's confirmation screen

A routine's name is its unit's without claude-inbox-: github-reviews, github-feedback,
or schedule-<entry> for each entry of the schedule.
`cc inbox <command>` runs these too, such as `cc inbox run github-reviews`.
config.json beside this file carries the tools' store paths and the module path, claude-sessions' modules included.
The module path goes onto sys.path here rather than into PYTHONPATH: the sessions started from here would inherit that.
"""

import json
import subprocess
import sys
from pathlib import Path

CONFIG_PATH = Path(__file__).with_name("config.json")
USAGE = (
    "usage: claude-inbox run <routine> | resume <routine> [<key>]"
    " | poll <routine> <command…> | open <offer> | routine <name> <config> | screen <name>"
)


def run(config, routine: str) -> None:
    unit = f"claude-inbox-{routine}.service"
    systemctl = config.tools["systemctl"]
    if (
        subprocess.run(
            [systemctl, "--user", "cat", unit], capture_output=True
        ).returncode
        != 0
    ):
        sys.exit(f"claude-inbox: no routine named {routine}")
    subprocess.run([systemctl, "--user", "start", "--no-block", unit], check=True)
    print(f"started {routine}; what it finds opens in the tmux inbox")
    print(f"  to see what it did: journalctl --user -u {unit}")


def resume(config, routine: str, key: str | None) -> None:
    """Reopens the item's session: the one its window started, else a past one by the item's session name,
    for a name with a + the latest of its kind."""
    import core
    import items
    import names
    import offers
    import sessions

    found = offers.every(core.offers_path(routine))
    if key is not None:
        found = [offer for offer in found if offer.record.get("key") == key]
    if not found:
        sys.exit(
            f"claude-inbox: {routine} has offered {'no ' + key if key else 'nothing'} to resume"
        )
    offer = max(found, key=lambda each: each.offered_at)
    item = items.from_record(offer.record)
    spec = core.kind(item)
    prefix = sessions.project_prefix(item.session.checkout)
    session_id, name = offer.session_id, item.session.name
    if spec:
        # cc numbers a round as it starts it, so only the round's own session knows its name, sc-4242/finish#3:
        # the one the window started, by its ID, never another round of the kind; with none recorded, the latest.
        rounds = names.find(sessions.claude_path(), spec, prefix)
        if session_id:
            latest = next((each for each in rounds if each.id == session_id), None)
        else:
            latest = names.to_resume(spec, rounds)
        if latest is None:
            sys.exit(
                f"claude-inbox: no session of {core.session_name(item)} to resume"
                + (
                    f": none has the ID {session_id} its window started"
                    if session_id
                    else ""
                )
            )
        session_id, name = latest.id, latest.name
    elif not session_id:
        latest = sessions.latest(
            core.current_sessions(config, offer, item)
            + sessions.find(sessions.claude_path(), item.session.name, prefix=prefix)
        )
        if latest is None:
            sys.exit(f"claude-inbox: no session named {name} to resume")
        session_id = latest.id
    # Never a second Claude Code on a session that is running, wherever it runs.
    # Of a kind's rounds, only this one: sc-4242/finish#2 running leaves sc-4242/finish free to resume.
    running = sessions.live_sessions(sessions.claude_path(), name)
    if any(session.id == session_id for session in running) if spec else running:
        sys.exit(f"claude-inbox: {name} is running in another window")
    # The profile the session was started with, picked on its confirmation screen, else the item's own.
    chosen = offer.profile or item.session.profile
    profile = ["-P", chosen] if chosen else []
    # The name first: cc names the window and checks an .envrc's session-name rule by the first -n or -r.
    core.start(
        config,
        item.session.checkout,
        None,
        profile + ["-n", name, "-r", session_id],
    )


def main() -> None:
    raw = json.loads(CONFIG_PATH.read_text())
    sys.path[1:1] = raw["pythonPath"]
    import core

    config = core.load_config(CONFIG_PATH)
    match sys.argv[1:]:
        case ["run", routine]:
            run(config, routine)
        case ["resume", routine, *key] if len(key) <= 1:
            resume(config, routine, key[0] if key else None)
        case ["poll", routine, *command] if command:
            core.poll(config, routine, command)
        case ["open", offer]:
            core.open_offer(config, Path(offer))
        case ["routine", "schedule", entry]:
            import schedule

            schedule.main(Path(entry), config.tools["systemd-analyze"])
        case ["routine", "github-reviews", routine_config]:
            import github_reviews

            github_reviews.main(Path(routine_config), config.command)
        case ["routine", "github-feedback", routine_config]:
            import github_feedback

            github_feedback.main(Path(routine_config), config.command)
        case ["screen", "github-reviews"]:
            import github_reviews_screen

            github_reviews_screen.main()
        case ["screen", "github-feedback"]:
            import github_feedback_screen

            github_feedback_screen.main()
        case _:
            sys.exit(USAGE)


if __name__ == "__main__":
    main()
