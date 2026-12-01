# tmux-inbox: opens windows in the inbox of the default tmux session, the section the navigator shows under "-- Inbox --".
# Anything that wants attention opens its window here, such as a scheduled Claude Code job (home/apps/claude-code/jobs).
#
#   tmux-inbox add [-n <name>] [-c <directory>] [--] <command> [<argument>...]
#       Opens a window running the command right under the inbox's header, above the windows already there, and prints its ID.
#       The window opens in the background. With no header in the session, one is made at its end, coloured blue.
#   tmux-inbox run <command> [<argument>...]
#       What an inbox window runs: the command, then nothing when it succeeds, which closes the window,
#       or a login shell in its place when it fails, so what it printed last stays on screen.
#
# The tools are called by store path rather than put on PATH: a tmux server this script has to start takes its environment,
# and every pane inherits it (modules/lib/tmux-default-session.nix).

tmux=@tmux@
session=default

die() {
	printf 'tmux-inbox: %s\n' "$1" >&2
	exit 1
}

# Prints the index of the inbox's header in the session, nothing when there is none.
# Any section header titled Inbox counts, in any case: tmux.navigator.conf's @navigator-section holds the rule for a header.
header_index() {
	local index title
	while IFS=' ' read -r index title; do
		if [[ "${title,,}" == inbox ]]; then
			printf '%s\n' "$index"
			return
		fi
	done < <("$tmux" list-windows -t "=$session" -F '#{window_index} #{E:@navigator-section}')
}

# Gives the window its navigator column while the navigator is open in the session, as prefix c does (tmux.conf),
# so whatever starts in it starts at the width it keeps rather than being squeezed on the first visit.
add_column() {
	local window_id=$1 fits
	fits=$("$tmux" display -p -t "$window_id" \
		"#{&&:#{@navigator-open},#{&&:#{==:#{@navigator-session},$session},#{e|>=:#{window_width},#{@navigator-min-width}}}}")
	if [[ "$fits" == 1 ]]; then
		"$tmux" split-window -hbf -d -l "$("$tmux" show -gv @navigator-width)" -t "$window_id" @navigatorPlaceholder@
	fi
}

# Makes the header at the end of the session and prints its index. Its one pane is a shell in the home directory,
# which makes it an empty section: the navigator leaves the pane out and the window switch keys step past it.
make_header() {
	local window_id
	window_id=$("$tmux" new-window -d -a -t "=$session:{end}" -n '-- Inbox --' -c "$HOME" -P -F '#{window_id}')
	"$tmux" set -w -t "$window_id" @navigator-section-colour blue
	add_column "$window_id"
	"$tmux" display -p -t "$window_id" '#{window_index}'
}

add() {
	local name='' directory_path=$PWD option
	local OPTIND=1
	while getopts ':n:c:' option; do
		case "$option" in
		n) name=$OPTARG ;;
		c) directory_path=$OPTARG ;;
		*) die "usage: tmux-inbox add [-n <name>] [-c <directory>] [--] <command> [<argument>...]" ;;
		esac
	done
	shift $((OPTIND - 1))
	(($# > 0)) || die "add takes the command the window runs"
	[[ -d "$directory_path" ]] || die "no directory $directory_path"

	# Jobs that fire together would otherwise each find no header and make one apiece.
	local lock_file="${TMUX_TMPDIR:-/tmp}/tmux-inbox-$UID.lock"
	exec {lock}>"$lock_file"
	@flock@ -w 30 "$lock" || die "another tmux-inbox add has held $lock_file for 30 seconds"

	# A server started here would inherit the lock's descriptor and hold the lock for as long as it runs.
	@tmuxDefaultSession@ {lock}>&-

	local index
	index=$(header_index)
	if [[ -z "$index" ]]; then
		index=$(make_header)
	fi

	# -a puts the window right after the header and moves the windows after it up by one, so the newest comes first.
	local -a window_args=(-d -a -t "=$session:$index" -c "$directory_path" -P -F '#{window_id}')
	if [[ -n "$name" ]]; then
		window_args+=(-n "$name")
	fi
	local self window_id
	self=$(@realpath@ "$0")
	window_id=$("$tmux" new-window "${window_args[@]}" -- "$self" run "$@")
	add_column "$window_id"
	printf '%s\n' "$window_id"
}

run() {
	local exit_code=0
	"$@" || exit_code=$?
	if ((exit_code == 0)); then
		exit 0
	fi
	printf '\nThe window'\''s command exited with status %s, so a shell takes its place.\n' "$exit_code" >&2
	exec "${SHELL:-/bin/sh}" -l
}

case "${1:-}" in
add)
	shift
	add "$@"
	;;
run)
	shift
	(($# > 0)) || die "run takes the command to run"
	run "$@"
	;;
*)
	die "usage: tmux-inbox add [-n <name>] [-c <directory>] [--] <command> [<argument>...]"
	;;
esac
