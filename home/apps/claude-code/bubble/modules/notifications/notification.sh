# shellcheck shell=bash
# Shows one notification a bubbled session asked for with claude-bubble-notify, once relay.sh has checked it, and acts on the click.
# The relay starts it in a systemd unit of its own: waiting for the click can take hours, and outlasts the session.
# A click opens the file when there is one; the Window button, or a click when there is no file,
# brings up the session's tmux window and the terminal showing it.
# The file may be a link, such as a pull request's, and with no pane there is no Window button.
# Usage: claude-bubble-notification <tmux-socket or ""> <tmux-pane or ""> <file, link or ""> <title> <body>
set -euo pipefail

tmux_socket=$1
tmux_pane=$2
file_path=$3
title=$4
body=$5

# Escapes the characters the notification body reads as markup.
escape_markup() {
	sed 's/&/\&amp;/g; s/</\&lt;/g; s/>/\&gt;/g'
}

# Selects the pane's window where the desktop terminal shows it, then focuses that terminal, or opens one attached.
show_window() {
	local window_id
	# A pane that has closed leaves nothing to show; display -p would answer for the current pane instead.
	if ! tmux -S "$tmux_socket" list-panes -a -F '#{pane_id}' | grep -qxF -- "$tmux_pane"; then
		return 0
	fi
	window_id=$(tmux -S "$tmux_socket" display -p -t "$tmux_pane" '#{window_id}')
	# The phone's session shares default's windows, so a window in both is selected in default, where the desktop terminal is attached.
	if tmux -S "$tmux_socket" list-windows -t =default -F '#{window_id}' 2>/dev/null | grep -qxF -- "$window_id"; then
		tmux -S "$tmux_socket" select-window -t "=default:$window_id"
	else
		tmux -S "$tmux_socket" select-window -t "$window_id"
	fi
	tmux -S "$tmux_socket" select-pane -t "$tmux_pane"
	@terminalLauncher@
}

# The app entry gives the notification its name and icon (bubble/package.nix).
notification_args=(--app-name='Claude Code' --icon=@icon@ --hint=string:desktop-entry:@desktopEntry@)
if [[ -n "$file_path" ]]; then
	notification_args+=(--action=default=Open --action=open=Open)
	if [[ -n "$tmux_pane" ]]; then
		notification_args+=(--action=window=Window)
	fi
elif [[ -n "$tmux_pane" ]]; then
	notification_args+=(--action=default=Window --action=window=Window)
fi

# notify-send --wait returns once the notification is clicked or dismissed and prints the name of the action chosen:
# default for a click on the notification itself, open or window for its buttons. One nobody touches for a day stops waiting.
action=$(timeout 1d notify-send "${notification_args[@]}" --wait "$title" "$(escape_markup <<<"$body")") || true
case "$action" in
default | open)
	if [[ -n "$file_path" ]]; then
		# xdg-open starts the viewer as a child of this unit, and systemd stops whatever is left in the unit once this returns.
		# In a scope of its own the viewer keeps running after the unit has gone.
		systemd-run --user --scope --quiet --collect --unit="claude-bubble-open-$(uuidgen).scope" xdg-open "$file_path" ||
			xdg-open "$file_path"
	else
		show_window
	fi
	;;
window)
	show_window
	;;
esac
