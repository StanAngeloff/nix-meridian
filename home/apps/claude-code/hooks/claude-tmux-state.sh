# shellcheck shell=bash
# Drive the tmux Claude Code traffic light from a Claude Code hook, and apply the resulting pane options.
#
# Working and idle are not decided here. Claude Code writes them into its own terminal title, which tmux exposes as #{pane_title}, and home/apps/tmux/claude-state.conf turns that into a dot. This script owns only what the title cannot say: that a prompt is waiting, and whether a finished turn has been looked at.
#
# Two entry points:
#   (stdin)                       a hook payload; resolves an action and applies it to $TMUX_PANE
#   --apply <pane> <action>       applies an action to a pane, for the bubble relay, which reaches tmux when the in-bubble hook cannot
#
# Actions: session-start, turn-start, blocked, blocked-agent:<agent ID>, turn-end, session-end.
# A sub-agent's prompt resolves to blocked and then, on a line of its own, blocked-agent with the ID of the agent asking,
# so a relay that does not know that line still latches and chimes on the first.
#
# Dry run: CLAUDE_TMUX_DRY_RUN=1 prints the resolved actions and never touches tmux or the bubble event channel.

# Is the user actually watching this pane?
# @claude-focused only exists once a focus event has fired for the pane, so a pane that has never gained or lost focus since the server started has no value at all. Reading that absence as "not watched" would mark a turn unread in a freshly created pane you are staring at, so it falls back to being the active pane of the active window. Once any focus event fires the fallback stops applying.
is_watched() {
	local pane_id="$1" focused
	focused="$(tmux show -pqv -t "$pane_id" @claude-focused 2>/dev/null || true)"
	if [ -n "$focused" ]; then
		[ "$focused" = 1 ]
		return
	fi
	[ "$(tmux display -p -t "$pane_id" '#{&&:#{pane_active},#{window_active}}' 2>/dev/null || echo 0)" = 1 ]
}

# Only the session's start and end clear @claude-blocked here.
# A turn starting or ending says nothing about a prompt: both happen while a sub-agent's prompt still waits,
# as a task notification or a message typed meanwhile starts a turn.
# claude-state.conf releases the latch once the title shows work again, which only an answered prompt brings.
apply_action() {
	local pane_id="$1" action="$2" agent_id
	case "$action" in
	session-start)
		tmux set -p -t "$pane_id" @claude-pane 1 2>/dev/null || true
		tmux set -pu -t "$pane_id" @claude-blocked 2>/dev/null || true
		tmux set -pu -t "$pane_id" @claude-blocked-agents 2>/dev/null || true
		tmux set -pu -t "$pane_id" @claude-unread 2>/dev/null || true
		;;
	blocked)
		tmux set -p -t "$pane_id" @claude-blocked 1 2>/dev/null || true
		;;
	blocked-agent:*)
		# Anything in the bubble can append to the relay's event channel, so only an ID's characters get through.
		agent_id="${action#blocked-agent:}"
		if [[ $agent_id =~ ^[A-Za-z0-9_-]+$ ]]; then
			tmux set -pa -t "$pane_id" @claude-blocked-agents "$agent_id " 2>/dev/null || true
		fi
		;;
	turn-start)
		tmux set -pu -t "$pane_id" @claude-unread 2>/dev/null || true
		;;
	turn-end)
		if is_watched "$pane_id"; then
			tmux set -pu -t "$pane_id" @claude-unread 2>/dev/null || true
		else
			tmux set -p -t "$pane_id" @claude-unread 1 2>/dev/null || true
		fi
		;;
	session-end)
		tmux set -pu -t "$pane_id" @claude-pane 2>/dev/null || true
		tmux set -pu -t "$pane_id" @claude-blocked 2>/dev/null || true
		tmux set -pu -t "$pane_id" @claude-blocked-agents 2>/dev/null || true
		tmux set -pu -t "$pane_id" @claude-unread 2>/dev/null || true
		;;
	esac
	tmux refresh-client -S 2>/dev/null || true
}

# A prompt is waiting; a sub-agent's also names the agent asking.
print_blocked() {
	local agent_id="$1"
	printf blocked
	[ -z "$agent_id" ] || printf '\nblocked-agent:%s' "$agent_id"
}

# Resolve the actions a hook payload implies, one per line. Prints nothing for events that no longer matter.
get_action() {
	local event agent_id tool
	# jq emits one field per line (comma operator); read one line at a time.
	# A single IFS=$'\t' read would collapse an empty agent_id field — tab is IFS whitespace, so consecutive tabs merge into one delimiter and tool_name slides into $agent_id.
	{
		IFS= read -r event || true
		IFS= read -r agent_id || true
		IFS= read -r tool || true
	} < <(jq -r '(.hook_event_name // ""), (.agent_id // ""), (.tool_name // "")')

	# A waiting prompt halts the whole session whoever raised it, so subagent-originated blocks count.
	case "$event" in
	PermissionRequest | Elicitation)
		print_blocked "$agent_id"
		return 0
		;;
	PreToolUse)
		case "$tool" in
		AskUserQuestion | ExitPlanMode) print_blocked "$agent_id" ;;
		esac
		return 0
		;;
	esac

	# Everything below is main-agent lifecycle. A subagent runs inside the parent's turn and must never start or end it.
	if [ -n "$agent_id" ]; then
		return 0
	fi

	case "$event" in
	SessionStart) printf session-start ;;
	UserPromptSubmit) printf turn-start ;;
	Stop | StopFailure) printf turn-end ;;
	SessionEnd) printf session-end ;;
	esac
	return 0
}

if [ "${1:-}" = --apply ]; then
	apply_action "$2" "$3"
	exit 0
fi

# Only an interactive session owns the pane. A headless one started inside it (`claude -p`, the Agent SDK) inherits TMUX_PANE or the bubble event channel, and its SessionEnd would clear the parent's light.
# Claude Code turns an inherited "cli" into "sdk-cli" under -p, and the SDK sets "sdk-ts" or "sdk-py"; unset reads as "cli", as Claude Code itself reads it.
[ "${CLAUDE_CODE_ENTRYPOINT:-cli}" = cli ] || exit 0

actions="$(get_action)"
[ -n "$actions" ] || exit 0

# Checked before the bubble branch: a dry run is an explicit request to touch nothing, and a bubbled session exports CLAUDE_BUBBLE_EVENT_FILE to every child, so testing from inside one would otherwise silently append to a live event channel instead of printing.
if [ "${CLAUDE_TMUX_DRY_RUN:-}" = 1 ]; then
	printf '%s\n' "$actions"
	exit 0
fi

# Inside the bubble there is no tmux socket. Forward the actions to the host-side relay, which owns every tmux write — including the watched check, which the bubble cannot make.
if [ -n "${CLAUDE_BUBBLE_EVENT_FILE:-}" ]; then
	printf '%s\n' "$actions" >>"$CLAUDE_BUBBLE_EVENT_FILE"
	exit 0
fi

[ -n "${TMUX_PANE:-}" ] || exit 0
while IFS= read -r action; do
	apply_action "$TMUX_PANE" "$action"
done <<<"$actions"
