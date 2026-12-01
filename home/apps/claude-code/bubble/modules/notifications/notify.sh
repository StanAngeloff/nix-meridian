# shellcheck shell=bash
# Asks the desktop for a notification, for a session that has finished work someone is waiting on, such as a scheduled job.
# Inside the bubble the request travels to the host-side relay through the session's event file;
# relay.sh checks it again, because anything in the bubble can write that file.
# A click on the notification opens the file given with --open, a Markdown or text file the host sees at the same path;
# its Window button, or a click when there is no file, brings up the session's tmux window (notification.sh).
# The relay runs only for a session started in a tmux pane, so elsewhere the request goes nowhere.
# Usage: claude-bubble-notify [--open <file>] <title> [<body>]
set -euo pipefail

usage() {
	echo "usage: claude-bubble-notify [--open <file>] <title> [<body>]" >&2
	exit 2
}

file_path=''
if [[ "${1:-}" == --open ]]; then
	[[ $# -ge 2 ]] || usage
	file_path=$2
	shift 2
fi
[[ $# -eq 1 || $# -eq 2 ]] || usage
title=$1
body=${2:-}
[[ -n "$title" ]] || usage

if [[ -n "$file_path" ]]; then
	if ! file_path=$(realpath -e -- "$file_path"); then
		echo "claude-bubble-notify: no file $file_path to open" >&2
		exit 1
	fi
	# Same rule as relay.sh's notify case.
	if [[ ! -f "$file_path" || ! "$file_path" =~ \.(md|txt)$ ]]; then
		echo "claude-bubble-notify: refusing to open $file_path: only Markdown and text files open from a notification" >&2
		exit 1
	fi
fi

if [[ -z "${CLAUDE_BUBBLE_EVENT_FILE:-}" ]]; then
	echo "claude-bubble-notify: not inside the bubble, so there is no relay to show the notification" >&2
	exit 1
fi
# jq writes the request on one line, escaping any newline in the text, so it cannot split into two requests.
printf 'notify:%s\n' "$(jq -cn --arg title "$title" --arg body "$body" --arg open "$file_path" \
	'{title: $title, body: $body, open: $open}')" >>"$CLAUDE_BUBBLE_EVENT_FILE"
