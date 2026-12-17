"""Behavior tests for the effort cc reports before a launch (home/apps/claude-code/initialize.zsh, _claude_print_effort).

The inbox's confirmation screen lights the level a session would start with, asking `claude-cc --print-effort`.
That answer must be the one the launch itself takes: the per-model table after the model aliases, an explicit --effort
or -e winning unless the model forces its level. Each case runs once per option that has broken zsh functions before.
"""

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
BASE_MODEL = "claude-opus-5-5[1m]"
CASES = [
    ([], "xhigh"),
    (["-m", "fable"], "high"),
    (["-m", "sonnet"], "max"),
    (["-e", "low"], "low"),
    (["--effort", "medium"], "medium"),
    (["--effort=high"], "high"),
    (["-m", "fable", "-e", "low"], "high"),
    (["-P", "personal", "-n", "sc-4242+finish", "prompt"], "xhigh"),
]


def effort(arguments, option=""):
    script = "\n".join(
        [
            f"setopt {option}" if option else "",
            "typeset -ga _claude_subcommand_names=( profiles remote )",
            f"source {INITIALIZE_FILE}",
            f"typeset -ga _cli_args=( {shlex.join(arguments)} )",
            f"_claude_expand_model_aliases {shlex.quote(BASE_MODEL)}",
            "_claude_print_effort",
        ]
    )
    result = subprocess.run(
        ["zsh", "-f", "-c", script], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


@pytest.mark.parametrize("option", HOSTILE_OPTIONS)
@pytest.mark.parametrize(
    ("arguments", "level"), CASES, ids=[" ".join(c[0]) or "none" for c in CASES]
)
def test_the_level_the_launch_would_take(arguments, level, option):
    assert effort(arguments, option) == f"{level}\n"
