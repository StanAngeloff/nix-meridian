# Bubblewrap isolation for Claude Code — the skeleton: session facts, the scratch directory, the cleanup trap and the lifecycle slots.
# Every concern (base mounts, gpg, github, notifications, …) is a module at bubble/modules/<name>/hooks.sh defining <module>_<phase>() hook functions; bubble/package.nix concatenates the definitions and generates the per-phase call lines, in a module order that is also the bwrap bind order — the module list and the ordering constraints live there.
# Slot markers are replaced wherever they appear, comments included — never mention one outside its slot.
# Hooks share the script's globals: the facts below, bwrap_args, and their own cross-phase variables.
#
# Boundary: host read-only, synthetic $HOME with only the project and ~/.claude writable, secrets excluded by allowlist, network + PID namespaces shared (loopback dev services and `ps` must work).
# Inner Bash sandbox is turned off via the alias's --settings.

set -euo pipefail

# Substituted at build time (builtins.replaceStrings — no import-from-derivation).
claudeBin="@claudeBin@"

project_path="$(pwd -P)"
user_name="$(id -un)"
user_id="$(id -u)"
home_path="$HOME"
xdg_runtime_path="${XDG_RUNTIME_DIR:-/run/user/$user_id}"

@logHelpers@

# Everything the launcher says is tagged: it interleaves with a session the user started for another purpose, so each line has to name its source.
bubble_prefix="claude-bubble:"

# $HOME abbreviated to ~ for announcements. The prefix match is anchored on a path boundary so a sibling home directory (/home/stanley next to /home/stan) is left alone.
abbreviate_home() {
	local path="$1"
	if [[ "$path" == "$home_path" || "$path" == "$home_path"/* ]]; then
		printf '%s' "~${path#"$home_path"}"
	else
		printf '%s' "$path"
	fi
}

# Arguments the bubble owns: --with-<grant>/--without-<grant> flags (declared by modules, see package.nix), -v/--volume specs (Docker-style host:container:mode), -P/--profile <name> (the account profile the session runs as, see modules/profiles), subcommand words followed by more arguments (handed to their handler), and --help/-h (for appending bubble docs). Every other argument passes to Claude Code untouched, so unknown --with-* spellings surface as Claude Code's own unknown-option error.
declare -A bubble_grants=()
@defaultGrantInitializers@
bubble_volumes=()
# Set by -P/--profile; the profiles module falls back to the default profile when it stays empty.
bubble_profile_name=""
claude_args=()
help_requested=""

# CLAUDE_BUBBLE_ARGS holds arguments to prepend, meant to be exported from a project's .envrc so a directory that always needs a grant stops depending on remembering it at the prompt. Prepending is what makes it safe to forget: the real command line is parsed afterwards and therefore wins, so --without-<grant> revokes an injected --with-<grant>, and a one-off session drops the defaults entirely with `CLAUDE_BUBBLE_ARGS= cc`.
# The value is announced because it can widen the boundary from a file in the current directory, and a boundary must never move invisibly. direnv adds no attack path of its own here — allowing an .envrc is already arbitrary code execution on cd — but it does mean allowing one now also extends trust to the bubble's mounts.
# xargs parses shell quoting so a quoted value survives as one argument, and unlike eval it will not run command substitution from that same project-local file. Without -r it would run the command once on empty input and inject a stray empty argument.
# What gets announced is the parsed result, never the raw variable: an unmatched quote makes xargs emit the tokens it read before the error and abandon the rest, so the two can differ, and the truncated tail may be exactly the --without-<grant> that was meant to revoke a default-on grant. Reporting what was applied keeps that visible instead of claiming the whole value took effect.
default_args=()
if [[ -n "${CLAUDE_BUBBLE_ARGS:-}" ]]; then
	mapfile -d '' -t default_args < <(xargs -r printf '%s\0' <<<"$CLAUDE_BUBBLE_ARGS")
	if [[ ${#default_args[@]} -gt 0 ]]; then
		# Verbatim, and deliberately not abbreviated like the effect lines below: this line exists to be an exact record of what xargs parsed, so a truncated tail stays recognisable as one.
		default_args_quoted="$(printf '%q ' "${default_args[@]}")"
		bubble_info "defaults: ${default_args_quoted% }"
	fi
fi

args=("${default_args[@]}" "$@")
index=0
while [[ $index -lt ${#args[@]} ]]; do
	argument="${args[$index]}"
	if [[ "$argument" == --with-?* && " @grantNames@ " == *" ${argument#--with-} "* ]]; then
		bubble_grants["${argument#--with-}"]=1
		bubble_info "grant '${argument#--with-}' active"
	elif [[ "$argument" == --without-?* && " @grantNames@ " == *" ${argument#--without-} "* ]]; then
		unset "bubble_grants[${argument#--without-}]"
		bubble_info "grant '${argument#--without-}' disabled"
	elif [[ ("$argument" == "-v" || "$argument" == "--volume") && $((index + 1)) -lt ${#args[@]} && "${args[$((index + 1))]}" == /* ]]; then
		index=$((index + 1))
		bubble_volumes+=("${args[$index]}")
	elif [[ "$argument" == "-m" && $((index + 1)) -lt ${#args[@]} ]]; then
		index=$((index + 1))
		model="${args[$index]}"
		[[ "$model" != claude-* ]] && model="claude-${model}"
		claude_args+=("--model" "$model")
	elif [[ ("$argument" == "-P" || "$argument" == "--profile") && $((index + 1)) -lt ${#args[@]} ]]; then
		index=$((index + 1))
		bubble_profile_name="${args[$index]}"
	elif [[ "$argument" == --profile=?* ]]; then
		bubble_profile_name="${argument#--profile=}"
	else
		# A registered subcommand word hands off to that subcommand's handler, before any bubble machinery starts,
		# when more arguments follow it, or when it comes last and the last argument for Claude before it is no option.
		# The bubble's own flags, such as --with-nix from the defaults, are not Claude's and do not count.
		# So `cc inbox` alone shows the handler's usage, while a Claude option value that happens to be a subcommand word
		# (e.g. -p profiles) is never hijacked. The cases are generated from the registry in package.nix.
		# _claude_is_subcommand_handoff in ../initialize.zsh mirrors this rule for cc's session checks; change both together.
		if [[ $((index + 1)) -lt ${#args[@]} || ${#claude_args[@]} -eq 0 || "${claude_args[-1]}" != -* ]]; then
			@subcommandDispatch@
		fi
		if [[ "$argument" == "--help" || "$argument" == "-h" ]]; then help_requested=1; fi
		claude_args+=("$argument")
	fi
	index=$((index + 1))
done

scratch_path="$(mktemp -d "/tmp/claude-bubble.$user_id.XXXXXX")"
# The launch's one identifier, unique among live sessions: every other per-session name reuses it,
# so the scope, the state directory and the event file of one session share a suffix.
bubble_id="${scratch_path##*.}"

@moduleFunctions@

# Cleanup hooks run twice on the happy path (the explicit call at the end, then the EXIT trap) and once on error paths,
# possibly before prepare ever ran — they must be idempotent and tolerate never-created paths.
# The hooks run before the scratch directory is removed, because what they tear down may live there:
# the seeded gnupg homedir the gpg agent is found by, sockets, the bubble's /tmp.
# Both call sites run it best-effort (`|| true` also suspends set -e inside it),
# so a failing hook skips neither the hooks after it nor the scratch removal;
# a closed pane takes the terminal with it, and any status line a hook prints then fails.
# Installed before the prepare hooks so nothing they create can leak.
cleanup() {
	@cleanupCalls@
	rm -rf "$scratch_path"
}
trap 'cleanup || true' EXIT

@prepareCalls@

bwrap_args=()
# Command prefix for modules that need to wrap bwrap itself (the lifetime module runs it inside a systemd scope);
# left empty, bwrap runs directly.
launcher_args=()

@mountCalls@

@environmentCalls@

# User-requested volumes (-v/--volume): parsed as host[:container[:mode]] following Docker semantics.
# The dev mode is ours: rw and ro mount without device access, so a device node bound that way exists inside but every open fails.
# A device without it stops the launch rather than producing a session where the device only looks present.
for volume_spec in "${bubble_volumes[@]}"; do
	volume_host="" volume_container="" volume_mode="rw"
	IFS=: read -r volume_host volume_container volume_mode_or_empty <<<"$volume_spec"
	if [[ -z "$volume_container" ]]; then
		volume_container="$volume_host"
	elif [[ "$volume_container" == "ro" || "$volume_container" == "rw" || "$volume_container" == "dev" ]]; then
		volume_mode="$volume_container"
		volume_container="$volume_host"
	fi
	if [[ -n "$volume_mode_or_empty" ]]; then
		volume_mode="$volume_mode_or_empty"
	fi
	if [[ "$volume_mode" != "dev" && (-b "$volume_host" || -c "$volume_host") ]]; then
		volume_suggestion="$volume_host"
		if [[ "$volume_container" != "$volume_host" ]]; then
			volume_suggestion+=":$volume_container"
		fi
		bubble_error "-v $volume_spec: $volume_host is a device, and only the dev mode makes it usable inside" \
			"to grant access to it, use: -v $volume_suggestion:dev"
		exit 1
	fi
	case "$volume_mode" in
	ro) bwrap_args+=(--ro-bind "$volume_host" "$volume_container") ;;
	dev) bwrap_args+=(--dev-bind "$volume_host" "$volume_container") ;;
	*) bwrap_args+=(--bind "$volume_host" "$volume_container") ;;
	esac
	# Only the interesting half: the arrow is noise when a volume lands on the same path it came from, which is the common case.
	volume_display="$(abbreviate_home "$volume_host")"
	if [[ "$volume_container" != "$volume_host" ]]; then
		volume_display+=" → $(abbreviate_home "$volume_container")"
	fi
	bubble_info "volume $volume_display ($volume_mode)"
done

bwrap_args+=(--chdir "$project_path")

@beforeRunCalls@

set +e
# The arguments go in on a file descriptor rather than the command line: /proc/<pid>/cmdline is world-readable,
# and the secrets module's --setenv pairs carry live credentials,
# so expanding the array here would publish them to every process on the host for the lifetime of the session.
# Process substitution keeps them in a pipe;
# a temporary file would trade that for the on-disk exposure the keyring migration closed,
# and a here-string cannot carry NUL separators because command substitution strips them.
# The whole array goes through, not just the secrets,
# so a module that starts injecting a value later is covered without revisiting this.
# The trade-off is that `ps` no longer shows the bubble's mount layout.
"${launcher_args[@]}" bwrap --args 3 -- "$claudeBin" "${claude_args[@]}" 3< <(printf '%s\0' "${bwrap_args[@]}")
exit_code=$?
set -e

@afterRunCalls@

# Claude Code has printed its own help by now; document the bubble-owned flags after it.
if [[ -n "$help_requested" ]]; then
	printf '%s' '@grantsHelp@'
	printf '\n  -v, --volume HOST[:CONTAINER[:MODE]]\n        Bind-mount HOST into the bubble at CONTAINER (default: same path).\n        MODE is rw (default), ro or dev. A device node needs dev, which gives\n        the bubble full access to it (for /dev/kvm, prefer --with-kvm).\n        May be repeated.\n'
	printf '\n  -P, --profile NAME\n        Run this session as account profile NAME rather than the default\n        (cc profiles list shows them). The default stays as it is.\n'
	printf '%s' '@subcommandsHelp@'
	printf '\nEnvironment:\n  CLAUDE_BUBBLE_ARGS\n        Arguments prepended to the command line, parsed with shell quoting.\n        Export it from a project .envrc for per-directory defaults; whatever\n        is given at the prompt is parsed afterwards and wins.\n'
fi

# Not redundant with the trap: without a direct call shellcheck cannot see the cleanup hooks invoked (SC2329).
cleanup || true

exit "$exit_code"
