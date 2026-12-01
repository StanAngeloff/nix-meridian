"""claude-reviews: pull requests waiting on Stan's review, offered in the tmux inbox (home/apps/tmux/inbox).

    claude-reviews poll                      one poll, which the claude-reviews timer runs every five minutes (poll.py)
    claude-reviews pick <owner/repo#number>  the picker an inbox window runs for one request (picker.py)

config.json beside this file carries the watched repositories, the prompt, the tools' store paths and the module path.
The module path goes onto sys.path here rather than into PYTHONPATH: the session the picker starts would inherit that.
"""

import json
import sys
from pathlib import Path

CONFIG_PATH = Path(__file__).with_name("config.json")


def main() -> None:
    sys.path[1:1] = json.loads(CONFIG_PATH.read_text())["pythonPath"]
    import poll

    config = poll.load_config(CONFIG_PATH)
    arguments = sys.argv[1:]
    if arguments == ["poll"]:
        poll.poll(config)
    elif len(arguments) == 2 and arguments[0] == "pick" and "#" in arguments[1]:
        import picker

        repository = arguments[1].split("#")[0]
        if repository not in config.repositories:
            watched = ", ".join(sorted(config.repositories))
            sys.exit(f"claude-reviews: {repository} is not watched; watched: {watched}")
        picker.main(config, arguments[1])
    else:
        sys.exit("usage: claude-reviews poll | claude-reviews pick <owner/repo#number>")


if __name__ == "__main__":
    main()
