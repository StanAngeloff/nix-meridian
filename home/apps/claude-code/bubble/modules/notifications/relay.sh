# shellcheck shell=bash
# Host-side notification relay for a bubbled Claude Code session.
# Tails the bubble event file written by the in-bubble hook, applies each action to the launching pane, and plays the chime;
# it also opens the links and starts the notifications the session asks for.
# Runs entirely host-side, where tmux, PipeWire and the desktop are reachable.
# Args: <event-file> <tmux-pane> <chime-mp3>
set -euo pipefail

event_file="$1"
tmux_pane="$2"
chime_file="$3"
# Same pattern as www-browser.sh: one http or https URL, without whitespace.
web_url_pattern='^https?://[^[:space:]]+$'
# The tmux server the session's pane belongs to, which a notification's Window button selects in; TMUX reads <socket>,<pid>,<session>.
tmux_socket=${TMUX:-}
tmux_socket=${tmux_socket%%,*}

# Checks a notify request, the JSON claude-bubble-notify wrote, and starts its notification in a systemd unit of its own.
# Anything in the bubble can append the line, so the fields are checked here:
# a title, and only an existing Markdown or text file to open.
notify() {
	local request=$1 title body file_path
	if ! title=$(jq -er '.title | strings | gsub("[[:space:]]+"; " ") | select(length > 0)' <<<"$request" 2>/dev/null); then
		logger -t claude-bubble-relay "refused a notification without a title: ${request:0:200}" || true
		return 0
	fi
	body=$(jq -r '.body | strings' <<<"$request" 2>/dev/null) || body=''
	file_path=$(jq -r '.open | strings' <<<"$request" 2>/dev/null) || file_path=''
	if [[ -n "$file_path" ]]; then
		if ! file_path=$(realpath -e -- "$file_path" 2>/dev/null) || [[ ! -f "$file_path" || ! "$file_path" =~ \.(md|txt)$ ]]; then
			logger -t claude-bubble-relay "refused a notification opening something other than a Markdown or text file: ${request:0:200}" || true
			return 0
		fi
	fi
	systemd-run --user --quiet --collect --no-block --unit="claude-bubble-notification-$(uuidgen)" \
		@notification@ "$tmux_socket" "$tmux_pane" "$file_path" "${title:0:200}" "${body:0:1000}" >/dev/null 2>&1 ||
		logger -t claude-bubble-relay "could not start the notification '${title:0:200}'" || true
}

# Tail appended lines; each is one action name, a tig-path-set:<path> directive, a www-browser:<url> or a notify:<json> request.
tail -n +1 -F "$event_file" 2>/dev/null | while IFS= read -r action; do
	[ -n "$action" ] || continue
	case "$action" in
	notify:*)
		notify "${action#notify:}"
		continue
		;;
	www-browser:*)
		# The boundary for claude-bubble-www-browser: anything in the bubble can append this line, so the URL is checked here.
		url="${action#www-browser:}"
		if [[ "$url" =~ $web_url_pattern ]]; then
			setsid --fork xdg-open "$url" </dev/null >/dev/null 2>&1 || true
		else
			logger -t claude-bubble-relay "refused to open a URL that is not plain http or https: ${url:0:200}" || true
		fi
		continue
		;;
	tig-path-set:*)
		tmux set -p -t "$tmux_pane" @tig_path "${action#tig-path-set:}" 2>/dev/null || true
		continue
		;;
	tig-path-unset)
		tmux set -pu -t "$tmux_pane" @tig_path 2>/dev/null || true
		continue
		;;
	esac
	if [ -n "$tmux_pane" ]; then
		claude-tmux-state --apply "$tmux_pane" "$action" || true
	fi
	if [ "$action" = blocked ]; then
		setsid --fork pw-play "$chime_file" >/dev/null 2>&1 || true
	fi
done
