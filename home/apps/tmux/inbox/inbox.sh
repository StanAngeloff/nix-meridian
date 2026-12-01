# tmux-inbox: opens windows in the inbox of the default tmux session, the section the navigator shows under "-- Inbox --".
# Anything that wants attention opens its window here, such as a scheduled Claude Code job (home/apps/claude-code/jobs).
#
#   tmux-inbox add [-n <name>] [-c <directory>] [--] <command> [<argument>...]
#       Opens a window running the command right under the inbox's header, above the windows already there, and prints its ID.
#       The window opens in the background. With no header in the session, one is made at its end, coloured blue.
#   tmux-inbox run <command> [<argument>...]
#       What an inbox window runs: the command, then nothing when it succeeds, which closes the window,
#       or a login shell in its place when it fails, so what it printed last stays on screen.
#       When the window was the last one under the header, the header goes with it.
#
# The tools are called by store path rather than put on PATH: a tmux server this script has to start takes its environment,
# and every pane inherits it (modules/lib/tmux-default-session.nix).

tmux=@tmux@
session=default
# Held while the header is found or made and a window placed under it, or the header closed: add and run share it.
lock_file="${TMUX_TMPDIR:-/tmp}/tmux-inbox-$UID.lock"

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

# Closes the inbox's header when the window $1, about to close, is the last one under it:
# the inbox comes and goes with what arrives in it.
# Only a header that is still an empty section goes, so a shell put to work in it stays.
close_header() {
	local window_id=$1 lock id title header_id='' found=0 others=0
	exec {lock}>"$lock_file" || return 0
	# A tmux-inbox add making or filling the header meanwhile would otherwise lose it.
	@flock@ -w 5 "$lock" || return 0
	while IFS=' ' read -r id title; do
		if [[ -z "$header_id" ]]; then
			if [[ "${title,,}" == inbox ]]; then
				header_id=$id
			fi
			continue
		fi
		# The next header ends the inbox's section.
		if [[ -n "$title" ]]; then
			break
		fi
		if [[ "$id" == "$window_id" ]]; then
			found=1
		else
			others=$((others + 1))
		fi
	done < <("$tmux" list-windows -t "=$session" -F '#{window_id} #{E:@navigator-section}' 2>/dev/null)
	if ((found == 1 && others == 0)) &&
		[[ "$("$tmux" display -p -t "$header_id" '#{E:@navigator-section-empty}' 2>/dev/null)" == 1 ]]; then
		"$tmux" kill-window -t "$header_id" 2>/dev/null || true
	fi
}

run() {
	local window_id='' exit_code=0
	# Read now: once the window has gone, display -p answers for whichever pane is current instead.
	if [[ -n "${TMUX_PANE:-}" ]]; then
		window_id=$("$tmux" display -p -t "$TMUX_PANE" '#{window_id}' 2>/dev/null) || window_id=''
	fi
	"$@" || exit_code=$?
	if ((exit_code != 0)); then
		printf '\nThe window'\''s command exited with status %s, so a shell takes its place.\n' "$exit_code" >&2
		"${SHELL:-/bin/sh}" -l || true
	fi
	# This window closes as run returns, whether its command succeeded or the shell after a failure was left.
	if [[ -n "$window_id" ]]; then
		close_header "$window_id"
	fi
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
