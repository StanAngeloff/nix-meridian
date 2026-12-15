#!/usr/bin/env python3
"""Check prose for grammar mistakes (Harper) and AI-writing tells (SlopSift) in one run.

Usage: proofread [--level info|warning|error] [FILE ...]
With no FILE, the text on standard input is checked as Markdown.
Exit status: 0 nothing at or above the level, 1 findings, 2 a usage error or a checker that failed.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

LEVELS = ("info", "warning", "error")

# Harper rules left off, each because it misfires on technical prose or enforces a convention this writing doesn't follow.
HARPER_IGNORED_RULES = (
    # Product names and identifiers (Tailscale, nixpkgs) are missing from its dictionary.
    "SpellCheck",
    # Reads a word it doesn't know as two it does: "tailnet" becomes "tail net", "adb" becomes "ad b".
    "SplitWords",
    # Takes lowercase list items, table cells and the dot in "package.nix" for the start of a sentence.
    "SentenceCapitalization",
    # Asks for Title Case headings, where this writing uses sentence case.
    "UseTitleCase",
    # "OK" is standard British spelling.
    "OkToOkay",
)

# Harper kinds that suggest a preference rather than report a mistake, ranked as info; every other kind is a warning.
# Harper names some kinds with a space ("Word Choice"), so they are compared with spaces removed.
HARPER_INFO_KINDS = frozenset({"Style", "Readability", "WordChoice", "Formatting"})

SLOPSIFT_LEVELS = {"info": "info", "warn": "warning", "error": "error"}

EXCERPT_LIMIT = 60


class CheckerFailed(Exception):
    """A checker exited abnormally or printed something other than its JSON report."""


@dataclass(frozen=True)
class Finding:
    line: int
    column: int
    level: str
    source: str
    rule: str
    message: str
    excerpt: str


@dataclass
class Report:
    display_name: str
    findings: list
    skipped: list


def quote(text):
    text = " ".join(text.split())
    if not text:
        return ""
    if len(text) > EXCERPT_LIMIT:
        text = text[: EXCERPT_LIMIT - 1] + "…"
    return f"“{text}”"


def describe_suggestions(matched_text, suggestions):
    """Turn Harper's matched text and suggestions into “a” → “an”, or “a” (Remove error)."""
    replacements = [
        suggestion.removeprefix("Replace with: ")
        for suggestion in suggestions
        if suggestion.startswith("Replace with: ")
    ]
    others = [
        suggestion
        for suggestion in suggestions
        if not suggestion.startswith("Replace with: ")
    ]
    excerpt = quote(matched_text)
    if replacements:
        excerpt += " → " + " or ".join(replacements)
    if others:
        excerpt += f" ({'; '.join(others)})"
    return excerpt


def harper_findings(report_json):
    findings = []
    for report in json.loads(report_json):
        for lint in report["lints"]:
            kind = lint["kind"].replace(" ", "")
            findings.append(
                Finding(
                    line=lint["line"],
                    column=lint["column"],
                    level="info" if kind in HARPER_INFO_KINDS else "warning",
                    source="grammar",
                    rule=lint["rule"],
                    message=lint["message"],
                    excerpt=describe_suggestions(
                        lint["matched_text"], lint["suggestions"]
                    ),
                )
            )
    return findings


def slopsift_findings(report_json):
    findings = []
    for report in json.loads(report_json):
        for message in report["messages"]:
            findings.append(
                Finding(
                    line=message["line"],
                    column=message["column"],
                    level=SLOPSIFT_LEVELS[message["level"]],
                    source="slop",
                    rule=message["ruleId"].rsplit("/", 1)[-1],
                    message=message["message"],
                    excerpt=quote(message["text"]),
                )
            )
    return findings


def run_harper(path, dialect):
    command = [
        "harper-cli",
        "lint",
        "--format",
        "json",
        "--quiet",
        "--no-color",
        "--dialect",
        dialect,
    ]
    command += ["--ignore", ",".join(HARPER_IGNORED_RULES), path]
    result = subprocess.run(command, capture_output=True, text=True)
    # A rule renamed or removed upstream only draws a warning, and the rule it stood for would then run unnoticed.
    if "Cannot disable unknown rule" in result.stderr:
        raise CheckerFailed(
            f"harper-cli no longer knows a rule proofread turns off:\n{result.stderr.strip()}"
        )
    if result.returncode not in (0, 1):
        raise CheckerFailed(
            f"harper-cli exited with {result.returncode} on {path}:\n{result.stderr.strip()}"
        )
    try:
        return harper_findings(result.stdout)
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise CheckerFailed(
            f"harper-cli printed a report proofread can't read ({error}) on {path}"
        ) from error


def run_slopsift(path):
    """Return SlopSift's findings, or None when it doesn't read this type of file."""
    # SlopSift reads its arguments as globs, so it gets the bare file name from inside the file's directory.
    directory, name = os.path.split(os.path.abspath(path))
    command = [
        "slopsift",
        name,
        "--format",
        "json",
        "--level",
        "info",
        "--no-ignore",
        "--exit-zero",
    ]
    result = subprocess.run(command, capture_output=True, text=True, cwd=directory)
    if result.returncode == 2 and "no supported files matched" in result.stderr:
        return None
    if result.returncode != 0:
        raise CheckerFailed(
            f"slopsift exited with {result.returncode} on {path}:\n{result.stderr.strip()}"
        )
    try:
        return slopsift_findings(result.stdout)
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise CheckerFailed(
            f"slopsift printed a report proofread can't read ({error}) on {path}"
        ) from error


def check(targets, dialect):
    """Run both checkers on every (path, display name) target at once and collect a report per target."""
    with ThreadPoolExecutor(max_workers=max(1, 2 * len(targets))) as executor:
        harper_runs = [
            executor.submit(run_harper, path, dialect) for path, _ in targets
        ]
        slopsift_runs = [executor.submit(run_slopsift, path) for path, _ in targets]
        reports = []
        for (_, display_name), harper_run, slopsift_run in zip(
            targets, harper_runs, slopsift_runs
        ):
            findings = harper_run.result()
            skipped = []
            slop = slopsift_run.result()
            # The note names no checker: an agent that learns a checker's name could run it outside proofread.
            if slop is None:
                skipped.append(
                    "AI-tell check skipped: proofread checks this type of file for grammar only."
                )
            else:
                findings += slop
            findings.sort(
                key=lambda finding: (finding.line, finding.column, finding.source)
            )
            reports.append(Report(display_name, findings, skipped))
    return reports


def plural(count, word):
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def render(reports, level):
    """Return the text to print and the exit status for the reports, showing findings at or above level."""
    threshold = LEVELS.index(level)
    lines = []
    counts = dict.fromkeys(LEVELS, 0)
    hidden = 0
    for report in reports:
        shown = [
            finding
            for finding in report.findings
            if LEVELS.index(finding.level) >= threshold
        ]
        hidden += len(report.findings) - len(shown)
        if not shown and not report.skipped:
            continue
        lines.append(report.display_name)
        lines += [f"  {note}" for note in report.skipped]
        positions = [f"{finding.line}:{finding.column}" for finding in shown]
        position_width = max(map(len, positions), default=0)
        level_width = max((len(finding.level) for finding in shown), default=0)
        source_width = max((len(finding.source) for finding in shown), default=0)
        rule_width = max((len(finding.rule) for finding in shown), default=0)
        for position, finding in zip(positions, shown):
            counts[finding.level] += 1
            lines.append(
                f"  {position:<{position_width}}  {finding.level:<{level_width}}  {finding.source:<{source_width}}"
                f"  {finding.rule:<{rule_width}}  {' '.join(filter(None, (finding.message, finding.excerpt)))}"
            )
    total = sum(counts.values())
    if total:
        parts = [
            plural(counts[name], name) for name in ("error", "warning") if counts[name]
        ]
        if counts["info"]:
            parts.append(f"{counts['info']} info")
        summary = f"{plural(total, 'finding')} ({', '.join(parts)})"
    else:
        summary = "No findings" if level == "info" else f"No findings at {level} level"
    if hidden:
        summary += f"; {hidden} below {level} hidden, --level info shows them"
    lines.append(summary + ".")
    return "\n".join(lines) + "\n", 1 if total else 0


def parse_arguments(arguments):
    parser = argparse.ArgumentParser(
        prog="proofread",
        description="Check prose for grammar mistakes and AI-writing tells. Reads standard input as Markdown when no FILE is given.",
    )
    parser.add_argument(
        "--level",
        choices=LEVELS,
        default="warning",
        help="lowest level to show (default: warning)",
    )
    parser.add_argument("files", nargs="*", metavar="FILE")
    return parser.parse_args(arguments)


def main(arguments=None):
    options = parse_arguments(sys.argv[1:] if arguments is None else arguments)
    dialect = os.environ.get("PROOFREAD_DIALECT")
    if not dialect:
        print(
            "proofread: PROOFREAD_DIALECT is not set; run the packaged proofread, which sets it",
            file=sys.stderr,
        )
        return 2
    # harper-cli checks a missing path as if it were the text to check, so every path is confirmed first.
    missing = [path for path in options.files if not os.path.isfile(path)]
    if missing:
        print(f"proofread: no such file: {', '.join(missing)}", file=sys.stderr)
        return 2
    if not options.files and sys.stdin.isatty():
        print("proofread: give a FILE or pipe the text in", file=sys.stderr)
        return 2
    try:
        if options.files:
            reports = check([(path, path) for path in options.files], dialect)
        else:
            with tempfile.TemporaryDirectory(prefix="proofread-") as directory:
                path = os.path.join(directory, "stdin.md")
                with open(path, "w", encoding="utf-8") as stream:
                    stream.write(sys.stdin.read())
                reports = check([(path, "stdin")], dialect)
    except CheckerFailed as error:
        print(f"proofread: {error}", file=sys.stderr)
        return 2
    text, status = render(reports, options.level)
    sys.stdout.write(text)
    return status


if __name__ == "__main__":
    sys.exit(main())
