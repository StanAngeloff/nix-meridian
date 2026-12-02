"""Behavior tests for cc's names with a + in home/apps/claude-code/initialize.zsh (_claude_resolve_session_name).

A stand-in claude-sessions answers as the real one does (home/apps/claude-code/sessions/main.py) and logs each call;
each case runs once per option that has broken zsh functions in this repository before.
"""

import os
import pathlib
import shlex
import subprocess

import pytest

INITIALIZE_FILE = (
    pathlib.Path(__file__).resolve().parents[2]
    / "home"
    / "apps"
    / "claude-code"
    / "initialize.zsh"
)
HOSTILE_OPTIONS = [
    "",
    "ksh_arrays",
    "sh_word_split",
    "no_nomatch",
    "glob_subst",
    "ksh_glob",
]
STAND_IN = """#!{bash}
printf '%s\\n' "$*" >> {log}
case "$1 $2" in
  "next sc-4242+finish") echo "sc-4242/finish#3" ;;
  "next sc-4242+") echo "sc-4242#2" ;;
  "resume sc-4242+finish") printf 'abc-123\\tsc-4242/finish#2\\n' ;;
  "resume sc-4242+start") echo "claude-sessions: no session sc-4242/start to resume" >&2; exit 1 ;;
  *) exit 3 ;;
esac
"""


@pytest.fixture
def sessions_command(tmp_path):
    log = tmp_path / "log"
    command = tmp_path / "claude-sessions"
    command.write_text(STAND_IN.format(bash=os.path.realpath("/bin/sh"), log=log))
    command.chmod(0o755)
    return command, log


def resolve(arguments, sessions_command, option="", cwd=None):
    command, _ = sessions_command
    script = "\n".join(
        [
            f"setopt {option}" if option else "",
            "typeset -ga _claude_subcommand_names=( profiles remote )",
            f"source {INITIALIZE_FILE}",
            f"typeset -ga _cli_args=( {shlex.join(arguments)} )",
            f"_claude_resolve_session_name {shlex.quote(str(command))} || exit 7",
            'print -rl -- "${_cli_args[@]}"',
        ]
    )
    return subprocess.run(
        ["zsh", "-f", "-c", script],
        capture_output=True,
        text=True,
        cwd=cwd,
        # /etc/zshenv on NixOS would put the system's PATH back, and git with it, whatever this one says.
        env={
            "PATH": os.environ["PATH"],
            "HOME": os.environ.get("HOME", "/tmp"),
            "__ETC_ZSHENV_SOURCED": "1",
        },
        check=False,
    )


@pytest.mark.parametrize("option", HOSTILE_OPTIONS)
@pytest.mark.parametrize(
    "arguments, expected",
    [
        (["-n", "sc-4242+finish"], ["-n", "sc-4242/finish#3"]),
        (
            ["-m", "opus", "--name=sc-4242+", "fix it"],
            ["-m", "opus", "--name=sc-4242#2", "fix it"],
        ),
        (
            ["-r", "sc-4242+finish", "go on"],
            ["-n", "sc-4242/finish#2", "-r", "abc-123", "go on"],
        ),
        (["--resume=sc-4242+finish"], ["-n", "sc-4242/finish#2", "--resume=abc-123"]),
        (["-n", "sc-5150+5151"], ["-n", "sc-5150+5151"]),
    ],
)
def test_a_plus_name_becomes_the_session_it_stands_for(
    arguments, expected, sessions_command, option, tmp_path
):
    result = resolve(arguments, sessions_command, option, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == expected


@pytest.mark.parametrize(
    "arguments",
    [
        ["-n", "sc-4242"],
        ["-r"],
        ["-r", "--model", "x+"],
        ["fix sc-4242+finish"],
        ["remote", "-n", "sc-4242+"],
    ],
)
def test_other_arguments_never_ask_claude_sessions(
    arguments, sessions_command, tmp_path
):
    result = resolve(arguments, sessions_command, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == arguments
    assert not sessions_command[1].exists()


def test_the_main_checkout_of_a_worktree_is_asked(sessions_command, tmp_path):
    checkout = tmp_path / "webapp"
    subprocess.run(["git", "init", "-q", str(checkout)], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(checkout),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.com",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "x",
        ],
        check=True,
    )
    worktree = tmp_path / "webapp-review"
    subprocess.run(
        ["git", "-C", str(checkout), "worktree", "add", "-q", str(worktree)], check=True
    )
    resolve(["-n", "sc-4242+finish"], sessions_command, cwd=worktree / ".")
    assert sessions_command[1].read_text() == f"next sc-4242+finish {checkout}\n"


def test_nothing_to_resume_stops_cc(sessions_command, tmp_path):
    result = resolve(["-r", "sc-4242+start"], sessions_command, cwd=tmp_path)
    assert result.returncode == 7
    assert "no session sc-4242/start to resume" in result.stderr
