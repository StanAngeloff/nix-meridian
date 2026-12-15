r"""Behaviour tests for home/apps/proofread, against the real build and the real checkers.

PROOFREAD_PACKAGE names the built package. From the repository root:

    export PROOFREAD_PACKAGE="$(nix build --no-link --print-out-paths --impure --expr \
      "let c = (builtins.getFlake \"path:$PWD\").nixosConfigurations.stan-latitude.config.home-manager.users.stan; \
       in builtins.head (builtins.filter (p: (p.pname or \"\") == \"proofread\") c.home.packages)")"
    nix shell --inputs-from "path:$PWD" nixpkgs#python3Packages.pytest nixpkgs#strace \
      --command pytest -p no:cacheprovider tests/proofread/test_package.py

Run them after every Harper or SlopSift bump: they fail when a rule proofread turns off is renamed,
or when either checker changes the report it prints.
"""

import os
import pathlib
import re
import subprocess

import pytest

NOTES = """# Release notes

This is a example of the the new release.

In today's fast-paced world, we delve into a robust, seamless experience that empowers teams. Experts agree this changes everything.

- the tailnet stays up after `nh os switch`;
- prefetch runs once, OK.
"""


@pytest.fixture(scope="session")
def proofread_path():
    value = os.environ.get("PROOFREAD_PACKAGE")
    if not value:
        pytest.fail("PROOFREAD_PACKAGE must name a built proofread package")
    return pathlib.Path(value) / "bin" / "proofread"


def run_proofread(proofread_path, arguments, cwd, input_text=None):
    return subprocess.run(
        [str(proofread_path), *arguments],
        cwd=cwd,
        input=input_text,
        capture_output=True,
        text=True,
        timeout=120,
    )


def rules_in(output):
    return re.findall(r"^  \d+:\d+\s+\w+\s+\w+\s+(\S+)", output, flags=re.MULTILINE)


def test_reports_both_checkers_and_none_of_the_rules_turned_off(
    proofread_path, tmp_path
):
    (tmp_path / "notes.md").write_text(NOTES)
    result = run_proofread(proofread_path, ["notes.md"], tmp_path)
    assert result.returncode == 1, result.stderr
    # The heading, the lowercase list item, "tailnet", "prefetch" and "OK" are what the turned-off rules would flag.
    assert rules_in(result.stdout) == [
        "AnA",
        "RepeatedWords",
        "evidence-cluster",
        "chatbot-idioms",
        "vague-attribution",
    ]
    assert result.stdout.startswith("notes.md\n")
    assert "“a” → “an”" in result.stdout


def test_level_error_keeps_only_errors(proofread_path, tmp_path):
    (tmp_path / "notes.md").write_text(NOTES)
    result = run_proofread(proofread_path, ["--level", "error", "notes.md"], tmp_path)
    assert rules_in(result.stdout) == ["chatbot-idioms"]
    assert result.returncode == 1


def test_level_info_shows_weak_signals(proofread_path, tmp_path):
    (tmp_path / "notes.md").write_text(NOTES)
    result = run_proofread(proofread_path, ["--level", "info", "notes.md"], tmp_path)
    assert "ai-vocabulary" in rules_in(result.stdout)


def test_reads_standard_input_as_markdown(proofread_path, tmp_path):
    result = run_proofread(
        proofread_path,
        [],
        tmp_path,
        input_text="# Notes\n\nThis is a example. Experts agree it works.\n",
    )
    assert result.returncode == 1, result.stderr
    assert result.stdout.startswith("stdin\n")
    assert rules_in(result.stdout) == ["AnA", "vague-attribution"]


def test_clean_text_passes(proofread_path, tmp_path):
    (tmp_path / "notes.md").write_text("The build passed on the first run.\n")
    result = run_proofread(proofread_path, ["notes.md"], tmp_path)
    assert (result.returncode, result.stdout) == (0, "No findings at warning level.\n")


def test_code_comments_get_grammar_only(proofread_path, tmp_path):
    (tmp_path / "default.nix").write_text(
        "# This is a example of the the comment.\n{ }\n"
    )
    result = run_proofread(proofread_path, ["default.nix"], tmp_path)
    assert "AI-tell check skipped" in result.stdout
    assert rules_in(result.stdout) == ["AnA", "RepeatedWords"]


def test_agents_never_learn_the_checkers_names(proofread_path, tmp_path):
    """An agent that learned a checker's name could run it outside proofread, through a package runner with a network."""
    (tmp_path / "notes.md").write_text(NOTES)
    (tmp_path / "default.nix").write_text("# This is a example.\n{ }\n")
    output = run_proofread(proofread_path, ["notes.md", "default.nix"], tmp_path).stdout
    skill_path = (
        proofread_path.parent.parent / "share" / "claude-code" / "skills" / "proofread"
    )
    for text in (output, *(path.read_text() for path in skill_path.iterdir())):
        assert not re.search(r"harper|slopsift", text, flags=re.IGNORECASE)


def test_both_checkers_run_without_a_network(proofread_path, tmp_path):
    """The harper-cli and node each process ends up running start only after that process has left the host's network."""
    (tmp_path / "notes.md").write_text("Experts agree it works.\n")
    trace_path = tmp_path / "traces"
    trace_path.mkdir()
    # -ff writes one file per process, so no call is split across lines by another process's output.
    subprocess.run(
        ["strace", "-ff", "-qq", "-e", "trace=unshare,execve", "-e", "signal=none"]
        + ["-o", str(trace_path / "trace"), str(proofread_path), "notes.md"],
        cwd=tmp_path,
        capture_output=True,
        timeout=120,
    )
    checkers = {}
    for process_trace_path in trace_path.iterdir():
        isolated = False
        program = None
        for call in process_trace_path.read_text().splitlines():
            if re.fullmatch(r"unshare\(CLONE_NEWUSER\|CLONE_NEWNET\)\s+= 0", call):
                isolated = True
            # A wrapper and the program it leads to share a name, and a failed execve is a PATH search miss,
            # so what a process ends up running is whatever its last successful execve started.
            execve = re.match(r'execve\("([^"]+)"', call)
            if execve and " = -1 " not in call:
                program = (os.path.basename(execve.group(1)), isolated)
        if program and program[0] in ("harper-cli", "node"):
            checkers[program[0]] = checkers.get(program[0], True) and program[1]
    assert checkers == {"harper-cli": True, "node": True}


def test_ships_the_fork_skill_and_its_guide(proofread_path):
    """The skill the experiment chose (version C): a short SKILL.md for the main session, GUIDE.md for the fork."""
    skill_path = (
        proofread_path.parent.parent / "share" / "claude-code" / "skills" / "proofread"
    )
    skill = (skill_path / "SKILL.md").read_text()
    assert skill.startswith("---\nname: proofread\n")
    assert 'subagent_type "fork"' in skill and "GUIDE.md" in skill
    assert "--level info" in (skill_path / "GUIDE.md").read_text()
