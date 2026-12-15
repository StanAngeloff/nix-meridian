"""Unit tests for home/apps/proofread/proofread.py, on checker reports recorded from harper-cli 3.3.0 and slopsift 0.12.0.

From the repository root:

    nix shell --inputs-from "path:$PWD" nixpkgs#python3Packages.pytest --command pytest -p no:cacheprovider tests/proofread/test_proofread.py
"""

import importlib.machinery
import importlib.util
import json
import os

import pytest

# The script has a .py suffix in the repository, but loading it by path keeps it out of sys.path like its sibling tests.
_SCRIPT_PATH = os.path.join(
    os.path.dirname(__file__), "..", "..", "home", "apps", "proofread", "proofread.py"
)
_LOADER = importlib.machinery.SourceFileLoader("proofread", _SCRIPT_PATH)
_SPEC = importlib.util.spec_from_loader("proofread", _LOADER)
proofread = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(proofread)


def harper_report(*lints):
    return json.dumps(
        [{"file": "notes.md", "lint_count": len(lints), "lints": list(lints)}]
    )


def harper_lint(
    rule="AnA",
    kind="Miscellaneous",
    line=3,
    column=9,
    matched_text="a",
    suggestions=("Replace with: “an”",),
):
    return {
        "rule": rule,
        "kind": kind,
        "span": {"char_start": 0, "char_end": 1},
        "line": line,
        "column": column,
        "message": "Incorrect indefinite article.",
        "priority": 31,
        "suggestions": list(suggestions),
        "matched_text": matched_text,
    }


def slopsift_report(*messages):
    return json.dumps(
        [
            {
                "filePath": "notes.md",
                "rulesetVersion": "slopsift@0.12.0",
                "messages": list(messages),
            }
        ]
    )


def slopsift_message(
    rule_id="ai-style/chatbot-idioms",
    level="error",
    line=5,
    column=12,
    text="fast-paced world",
):
    return {
        "ruleId": rule_id,
        "category": "meta",
        "confidence": "high",
        "start": 0,
        "end": len(text),
        "text": text,
        "message": "Editorialising / chatbot filler.",
        "line": line,
        "column": column,
        "severity": 2,
        "level": level,
    }


def finding(
    line=1,
    column=1,
    level="warning",
    source="grammar",
    rule="AnA",
    message="Message.",
    excerpt="“a”",
):
    return proofread.Finding(line, column, level, source, rule, message, excerpt)


def test_harper_mistake_kinds_are_warnings():
    (result,) = proofread.harper_findings(
        harper_report(harper_lint(kind="Miscellaneous"))
    )
    assert result == finding(
        3, 9, "warning", "grammar", "AnA", "Incorrect indefinite article.", "“a” → “an”"
    )


@pytest.mark.parametrize("kind", ["Style", "Readability", "Word Choice", "Formatting"])
def test_harper_preference_kinds_are_info(kind):
    (result,) = proofread.harper_findings(harper_report(harper_lint(kind=kind)))
    assert result.level == "info"


@pytest.mark.parametrize(
    "kind", ["Grammar", "Repetition", "Agreement", "Typo", "Word Order", "Punctuation"]
)
def test_harper_other_kinds_are_warnings(kind):
    (result,) = proofread.harper_findings(harper_report(harper_lint(kind=kind)))
    assert result.level == "warning"


def test_harper_lists_every_replacement():
    lint = harper_lint(
        matched_text="recieve",
        suggestions=("Replace with: “receive”", "Replace with: “relieve”"),
    )
    (result,) = proofread.harper_findings(harper_report(lint))
    assert result.excerpt == "“recieve” → “receive” or “relieve”"


def test_harper_shows_suggestions_that_are_not_replacements():
    lint = harper_lint(matched_text="decisions", suggestions=("Insert “,”",))
    (result,) = proofread.harper_findings(harper_report(lint))
    assert result.excerpt == "“decisions” (Insert “,”)"


@pytest.mark.parametrize(
    ("level", "expected"), [("info", "info"), ("warn", "warning"), ("error", "error")]
)
def test_slopsift_levels(level, expected):
    (result,) = proofread.slopsift_findings(
        slopsift_report(slopsift_message(level=level))
    )
    assert result.level == expected


def test_slopsift_rule_drops_the_rulepack():
    (result,) = proofread.slopsift_findings(slopsift_report(slopsift_message()))
    assert result == finding(
        5,
        12,
        "error",
        "slop",
        "chatbot-idioms",
        "Editorialising / chatbot filler.",
        "“fast-paced world”",
    )


def test_long_excerpts_are_cut_on_one_line():
    text = "In today's fast-paced world,\nwe delve into a robust, seamless experience that empowers teams."
    excerpt = proofread.quote(text)
    assert "\n" not in excerpt
    assert len(excerpt) == proofread.EXCERPT_LIMIT + 2
    assert excerpt.endswith("…”")


def test_empty_excerpt_adds_nothing_to_the_line():
    report = proofread.Report(
        "stdin",
        [
            finding(
                level="info", message="No prose was found.", excerpt=proofread.quote("")
            )
        ],
        [],
    )
    text, _ = proofread.render([report], "info")
    assert "No prose was found.\n" in text


def test_render_hides_findings_below_the_level():
    report = proofread.Report(
        "notes.md",
        [
            finding(1, 1, "info", rule="ai-vocabulary"),
            finding(2, 1, "warning", rule="AnA"),
            finding(3, 1, "error", rule="chatbot-idioms"),
        ],
        [],
    )
    text, status = proofread.render([report], "warning")
    assert "ai-vocabulary" not in text
    assert "AnA" in text and "chatbot-idioms" in text
    assert text.endswith(
        "2 findings (1 error, 1 warning); 1 below warning hidden, --level info shows them.\n"
    )
    assert status == 1


def test_render_aligns_columns_within_a_file():
    report = proofread.Report(
        "notes.md",
        [
            finding(3, 9, "warning", "grammar", "AnA"),
            finding(12, 120, "error", "slop", "chatbot-idioms"),
        ],
        [],
    )
    text, _ = proofread.render([report], "info")
    first, second = text.splitlines()[1:3]
    assert first.index("Message.") == second.index("Message.")


def test_render_with_nothing_shown_is_a_success():
    report = proofread.Report("notes.md", [finding(level="info")], [])
    assert proofread.render([report], "warning") == (
        "No findings at warning level; 1 below warning hidden, --level info shows them.\n",
        0,
    )


def test_render_with_no_findings_at_all():
    assert proofread.render([proofread.Report("notes.md", [], [])], "info") == (
        "No findings.\n",
        0,
    )


def test_render_shows_skipped_checks_without_findings():
    report = proofread.Report(
        "flake.nix",
        [],
        ["AI-tell check skipped: proofread checks this type of file for grammar only."],
    )
    text, status = proofread.render([report], "warning")
    assert text.startswith("flake.nix\n  AI-tell check skipped")
    assert status == 0


def test_main_needs_the_dialect(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("PROOFREAD_DIALECT", raising=False)
    (tmp_path / "notes.md").write_text("Text.\n")
    assert proofread.main([str(tmp_path / "notes.md")]) == 2
    assert "PROOFREAD_DIALECT" in capsys.readouterr().err


def test_main_refuses_a_missing_file(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("PROOFREAD_DIALECT", "en_GB")
    assert proofread.main([str(tmp_path / "missing.md")]) == 2
    assert "no such file" in capsys.readouterr().err
