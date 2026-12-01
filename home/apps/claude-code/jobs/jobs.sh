# claude-jobs: runs and resumes the Claude Code jobs declared under nix-meridian.claude.jobs (./default.nix).
#
#   claude-jobs execute <job.json>   one run of a job, started by the job's systemd service
#   cc jobs run <job>                start a job's service now instead of waiting for its schedule
#   cc jobs resume <job> [run]       reopen a run's session in this terminal, the latest run unless one is named
#
# A run opens a window in the tmux inbox (tmux-inbox) with an interactive session in it, and the service ends there.
# The window is where the run is watched, answered and picked up again; it closes when the session ends well.
# A run keeps run.json in $XDG_STATE_HOME/claude-cc/jobs/<job>/<run>/ for cc jobs resume, with latest linked to the newest run.
# The run's name is its stamp, computed once and shared by the directory, the session name and the output file.
# Sessions start through claude-cc and windows open through tmux-inbox, both found on PATH.
# claude-bubble ships this script as its `cc jobs` subcommand,
# so naming claude-cc's store path here would make each package depend on the other.

state_root="${XDG_STATE_HOME:-$HOME/.local/state}/claude-cc/jobs"
# Where cc keeps the window keyword of each session name (_claude_window_keyword_path in ../initialize.zsh).
keyword_path="${XDG_STATE_HOME:-$HOME/.local/state}/claude-cc/keywords"

# Like `cc profiles`, this command leaves bubble_prefix empty, so the severity word leads and results print bare.

# First argument is the message, any further ones are continuation lines.
die() {
	bubble_error "$@"
	exit 1
}

# Prints a number of seconds the way a person says it: 90s, 2min, 1h 30min.
human_span() {
	local seconds=$1
	if ((seconds < 60)); then
		printf '%ss' "$seconds"
	elif ((seconds < 3600)); then
		printf '%smin' $((seconds / 60))
	elif ((seconds % 3600 == 0)); then
		printf '%sh' $((seconds / 3600))
	else
		printf '%sh %smin' $((seconds / 3600)) $((seconds % 3600 / 60))
	fi
}

# Prints the epoch of the job's latest scheduled slot at or before $1 and at most $2 seconds before it. Fails when there is none.
latest_slot() {
	local now=$1 span=$2 config=$3 latest='' at slot
	while IFS= read -r at; do
		while IFS= read -r slot; do
			slot=$(date -u -d "$slot" +%s)
			if ((slot <= now)) && [[ -z "$latest" || "$slot" -gt "$latest" ]]; then
				latest=$slot
			fi
		done < <(systemd-analyze calendar --base-time="@$((now - span))" --iterations=100 "$at" | sed -n 's/^ *(in UTC): //p')
	done < <(jq -r '.triggers.schedule.at[]' "$config")
	if [[ -z "$latest" ]]; then
		return 1
	fi
	printf '%s\n' "$latest"
}

execute() {
	local config=$1
	local name prompt cwd profile prefix drift now slot='' span stamp run suffix=1 run_path output
	name=$(jq -r '.name' "$config")
	prompt=$(jq -r '.prompt' "$config")
	cwd=$(jq -r '.session.cwd' "$config")
	profile=$(jq -r '.session.profile // empty' "$config")
	prefix=$(jq -r '.session.prefix' "$config")
	now=$(date +%s)

	# systemd sets TRIGGER_UNIT only when the job's timer started the service.
	# A run started by hand runs at once and takes its start time as its name.
	# A timer's run takes the time of its slot, which lies in the past when the timer catches up.
	if [[ -n "${TRIGGER_UNIT:-}" ]]; then
		drift=$(jq -r '.triggers.schedule["maximum-drift-seconds"] // empty' "$config")
		if [[ -n "$drift" ]]; then
			if ! slot=$(latest_slot "$now" "$drift" "$config"); then
				bubble_info "skipped $name, its last scheduled time is more than $(human_span "$drift") back"
				return 0
			fi
		else
			# Without a maximum drift every missed slot runs.
			# The run takes the time of the latest slot within the last month as its name, or its start time when the search finds none.
			for span in 60 3600 86400 2678400; do
				if slot=$(latest_slot "$now" "$span" "$config"); then
					break
				fi
			done
		fi
	fi
	stamp=$(date -d "@${slot:-$now}" +%Y-%m-%dT%H:%M)

	run=$stamp
	while [[ -e "$state_root/$name/$run" ]]; do
		suffix=$((suffix + 1))
		run="$stamp-$suffix"
	done
	run_path="$state_root/$name/$run"
	mkdir -p "$run_path"
	ln -sfn "$run" "$state_root/$name/latest"

	output=$(jq -r '.output // empty' "$config")
	output=${output//"{{run}}"/$run}
	prompt=${prompt//"{{output}}"/$output}
	if [[ -n "$output" ]]; then
		mkdir -p "$(dirname "$output")"
	fi

	# Only the session knows when its work is done, so the prompt asks it for the notification (claude-bubble-notify).
	# The runner has ended by then, and cannot tell a finished run from a stuck one either.
	local notify_command='claude-bubble-notify'
	if [[ -n "$output" ]]; then
		notify_command+=" --open $output"
	fi
	prompt+=" When the work is done, run \`$notify_command \"<title>\" \"<summary>\"\` with a short title and a summary of one or two lines."
	prompt+=" If you cannot finish, run it with what stopped you instead."

	local session_id session_name
	session_id=$(uuidgen)
	session_name="$prefix$name-$run"
	jq --arg run "$run" --arg id "$session_id" --arg session_name "$session_name" --arg output "$output" \
		'{job: .name, run: $run, "session-id": $id, "session-name": $session_name, output: $output, session: .session}' \
		"$config" >"$run_path/run.json"

	# The job's name in words becomes the window's keyword:
	# cc reads the keyword saved for a session name when it names the window repository@session[keyword] (../initialize.zsh),
	# here and again on cc jobs resume. The file takes the part of the session name cc keeps, as _claude_window_session_name cuts it.
	local title
	title=$(jq -r '.title // empty' "$config")
	if [[ -n "$title" ]]; then
		mkdir -p "$keyword_path"
		printf '%s\n' "$title" >"$keyword_path/${session_name%%[+/@#.!?[:space:]]*}"
	fi

	local -a session_args=()
	if [[ -n "$profile" ]]; then
		session_args+=(-P "$profile")
	fi
	session_args+=(-n "$session_name" --session-id "$session_id" "$prompt")

	# direnv loads the .envrc the directory or a parent holds, such as extra bubble binds or a session-name rule, as a shell does on cd,
	# and refuses an .envrc that was never allowed.
	# Both run by full path, as the window starts with the tmux server's PATH, not this service's.
	local window_id
	window_id=$(tmux-inbox add -n "$session_name" -c "$cwd" -- \
		"$(command -v direnv)" exec . "$(command -v claude-cc)" "${session_args[@]}")
	bubble_info "opened $name in the tmux inbox, window $window_id" "session $session_name"
}

run() {
	local name=$1
	systemctl --user cat "claude-job-$name.service" >/dev/null 2>&1 || die "no job named $name"
	systemctl --user start --no-block "claude-job-$name.service"
	bubble_info "started $name, its window opens in the tmux inbox" "if none does, read journalctl --user -u claude-job-$name"
}

resume() {
	local name=$1 run=$2 run_file profile
	run_file="$state_root/$name/$run/run.json"
	if [[ ! -f "$run_file" && "$run" == latest ]]; then
		die "job $name has no runs yet" "its runs land in $state_root/$name"
	fi
	[[ -f "$run_file" ]] || die "job $name has no run $run" "its runs are in $state_root/$name"
	profile=$(jq -r '.session.profile // empty' "$run_file")

	local -a session_args=()
	if [[ -n "$profile" ]]; then
		session_args+=(-P "$profile")
	fi
	# Claude Code takes a name after -r as a search in its resume picker, so the session opens by its ID.
	# The name goes first: cc names the tmux window and checks an .envrc's session-name rule by the first -n or -r.
	session_args+=(-n "$(jq -r '."session-name"' "$run_file")" -r "$(jq -r '."session-id"' "$run_file")")

	cd "$(jq -r '.session.cwd' "$run_file")"
	direnv exec . claude-cc "${session_args[@]}"
}

usage() {
	cat >&2 <<'USAGE'
Usage: cc jobs <command> [args]

Commands:
  run <job>             Start a job now instead of waiting for its schedule; its window opens in the tmux inbox
  resume <job> [<run>]  Reopen a run's session in this terminal, the latest run unless <run> names one

The jobs are nix-meridian.claude.jobs. Each run keeps run.json in ~/.local/state/claude-cc/jobs/<job>/<run>/.
USAGE
	exit 1
}

case "${1:-}" in
execute)
	[[ $# -eq 2 ]] || die "execute takes the job file its service passes" "usage: claude-jobs execute <job.json>"
	execute "$2"
	;;
run)
	[[ $# -eq 2 ]] || die "job name required" "usage: cc jobs run <job>"
	run "$2"
	;;
resume)
	[[ $# -eq 2 || $# -eq 3 ]] || die "job name required" "usage: cc jobs resume <job> [<run>]"
	resume "$2" "${3:-latest}"
	;;
*)
	usage
	;;
esac
