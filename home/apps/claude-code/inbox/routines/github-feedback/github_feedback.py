"""The github-feedback routine: reviews of Stan's own pull requests, as inbox items (items.py), from one GitHub search.

The search finds his open pull requests in the watched repositories.
A review counts when a person gave it: Stan's own, which every reply of his in a thread is, and a bot's do not.
Each pull request with such a review becomes an item keyed owner/name#number.
Its revision is the latest of those reviews, and its answer the latest of Stan's own reviews and comments,
so the round is every review since he last replied: each reviewer's latest verdict, a comment only when they gave none.
The session finishes the story: the repository's entry (entries/<owner>--<name>.nix) gives its checkout, name, prompts
and profile, with {{repository}}, {{number}}, {{journal}}, {{story}} and {{verdict}} filled in,
the verdict in words, such as "a request for changes from @bob and an approval from @alice".
The journal is one folder in the entry's folder of journals: the one for a story the branch or the title names,
the one named for the branch, as chore-<slug> or <slug> for chore/<slug>, or the one named for the number, pr-<number>.
Only when none of them is there do the stories the description names count, as a description names other stories too.
With no journal, an entry's prompts.withoutJournal still offers the round: that session looks for the work itself,
as a journal of a story may well mention the pull request, and a pull request made without one is dismissed.
An entry without it, or more than one journal, leaves no session to start: the item carries the problem,
which a notification shows.
"""

import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import items

QUERY = """
query($search: String!) {
  viewer { login }
  search(type: ISSUE, first: 50, query: $search) {
    nodes {
      ... on PullRequest {
        number
        title
        url
        body
        headRefName
        repository { nameWithOwner }
        reviews(last: 100) { nodes { state submittedAt author { __typename login } } }
        comments(last: 100) { nodes { createdAt author { login } } }
      }
    }
  }
}
"""

# Each verdict, strongest first: the screen's heading, its words in the prompt,
# and how its label reads in the navigator (items.py): a comment is no rejection, but no approval either.
VERDICTS = {
    "CHANGES_REQUESTED": ("Changes requested", "a request for changes", "bad"),
    "COMMENTED": ("Commented", "a comment", "mixed"),
    "APPROVED": ("Approved", "an approval", "good"),
}
# What GitHub shows for a review whose author's account has gone.
GHOST = "ghost"
STORY = re.compile(r"\bsc-([0-9]+)", re.IGNORECASE)
JOURNAL_STORIES = re.compile(r"sc-([0-9]+(?:\+[0-9]+)*)(?:-|$)")


@dataclass(frozen=True)
class Review:
    login: str
    state: str
    submitted_at: str


@dataclass(frozen=True)
class Journal:
    name: str
    story: str  # the sc-<id> the pull request names and the journal is for, else the journal's own name
    found_by: str  # what named it: the branch, the title, the number or the description


def search_terms(repositories: list[str]) -> str:
    return " ".join(
        ["is:pr", "is:open", "author:@me"]
        + [f"repo:{repository}" for repository in repositories]
    )


def fill(template: str, values: dict[str, str]) -> str:
    """Each {{name}} filled in, as the schedule fills {{output}} and {{run}}; other text stays as written."""
    for name, value in values.items():
        template = template.replace("{{" + name + "}}", value)
    return template


def stories(text: str) -> list[str]:
    """The stories the text names, sc-4242 as 4242, in the order it names them."""
    return list(dict.fromkeys(STORY.findall(text)))


def journal_stories(name: str) -> list[str]:
    """The stories a journal is for by its name: sc-4242-faster-export for 4242, sc-5150+5151 for both."""
    match = JOURNAL_STORIES.match(name)
    return match[1].split("+") if match else []


def journals(
    names: list[str], number: int, head: str, title: str, body: str
) -> list[Journal]:
    """The journals the pull request names (see the module's description), the first way that named each one."""
    found: dict[str, Journal] = {}

    def by_story(ids: list[str], found_by: str) -> None:
        for story in ids:
            for name in names:
                if story in journal_stories(name):
                    found.setdefault(name, Journal(name, f"sc-{story}", found_by))

    by_story(stories(head), "the branch")
    by_story(stories(title), "the title")
    for name in names:
        own = journal_stories(name)
        story = f"sc-{own[0]}" if own else name
        if name in (head.replace("/", "-"), head.split("/", 1)[-1]):
            found.setdefault(name, Journal(name, story, "the branch"))
        if re.fullmatch(rf"pr-{number}(-.*)?", name):
            found.setdefault(name, Journal(name, story, "the number"))
    if not found:
        by_story(stories(body), "the description")
    return list(found.values())


def problem(found: list[Journal], number: int, head: str, title: str) -> str:
    """Why no session starts: the journals that match when there are several, else what was looked for."""
    if len(found) > 1:
        return f"{len(found)} journals match: {', '.join(journal.name for journal in found)}"
    looked_for = [f"sc-{story}" for story in stories(f"{head} {title}")]
    looked_for += [f"the branch {head}", f"pr-{number}"]
    return f"No journal for {', '.join(looked_for[:-1])} or {looked_for[-1]}"


def in_words(round_: list[Review]) -> str:
    """The round's verdicts as the prompt says them: a request for changes from @bob and an approval from @alice."""
    said = [f"{VERDICTS[review.state][1]} from @{review.login}" for review in round_]
    return said[0] if len(said) == 1 else f"{', '.join(said[:-1])} and {said[-1]}"


def to_items(
    response: dict, repositories: dict, screen: list[str], listed=os.listdir
) -> list[dict]:
    """The search's pull requests with a review by a person as items; listed lists a folder of journals."""
    data = response["data"]
    login = data["viewer"]["login"]
    found = []
    for node in data["search"]["nodes"]:
        if not node:
            continue
        repository = node["repository"]["nameWithOwner"]
        entry = repositories.get(repository)
        if entry is None:
            continue
        reviews = [
            Review(
                (review.get("author") or {}).get("login") or GHOST,
                review["state"],
                review["submittedAt"],
            )
            for review in node["reviews"]["nodes"]
            if review
            and review.get("submittedAt")
            and review["state"] in VERDICTS
            and (review.get("author") or {}).get("__typename") != "Bot"
        ]
        theirs = [review for review in reviews if review.login != login]
        if not theirs:
            continue
        own = [review.submitted_at for review in reviews if review.login == login]
        own += [
            comment["createdAt"]
            for comment in node["comments"]["nodes"]
            if comment and (comment.get("author") or {}).get("login") == login
        ]
        answered_at = max(own, key=items.timestamp, default=None)
        since = items.timestamp(answered_at)
        theirs.sort(key=lambda review: items.timestamp(review.submitted_at))
        unanswered = [
            review
            for review in theirs
            if since is None or items.timestamp(review.submitted_at) > since
        ]
        # A round he has answered keeps each reviewer's latest review for its details; the core offers it no more.
        # A reviewer's approval or request for changes stands over their later comments, such as a reply in a thread,
        # as GitHub keeps it.
        latest: dict[str, Review] = {}
        for review in unanswered or theirs:
            standing = latest.get(review.login)
            if not (
                review.state == "COMMENTED"
                and standing
                and standing.state != "COMMENTED"
            ):
                latest[review.login] = review
        round_ = sorted(
            latest.values(),
            key=lambda review: (
                list(VERDICTS).index(review.state),
                review.submitted_at,
            ),
        )
        number = node["number"]
        head = node["headRefName"]
        title = node["title"]
        body = node.get("body") or ""
        try:
            names = sorted(
                name for name in listed(entry["journals"]) if not name.startswith(".")
            )
        except OSError:
            names = []
        matched = journals(names, number, head, title, body)
        journal = matched[0] if len(matched) == 1 else None
        heading, _, tone = VERDICTS[round_[0].state]
        key = f"{repository}#{number}"
        # Without a journal it still has a name: the story the pull request names, else its number.
        named = stories(f"{head} {title}")
        story = (
            journal.story if journal else f"sc-{named[0]}" if named else f"pr-{number}"
        )
        # A session that is not for a story goes by x-, as Stan names such sessions (x-review-pr-…),
        # and as a checkout's session-name rule may require: sc- or x- and nothing else.
        if not story.startswith("sc-"):
            story = f"x-{story}"
        values = {
            "repository": repository,
            "number": str(number),
            "journal": journal.name if journal else "",
            "story": story,
            "verdict": in_words(round_),
        }
        prompts = entry["prompts"]
        unlinked = None if matched else prompts.get("withoutJournal")
        record = {
            "key": key,
            "title": title,
            "revision": theirs[-1].submitted_at,
            "answered_at": answered_at,
            "heading": heading,
            "summary": f"{key} · {', '.join('@' + review.login for review in round_)}",
            "label": f"{heading.lower()} #{number}",
            "icon": "pull-request",
            "tone": tone,
            "link": node["url"],
            "session": {
                "checkout": entry["checkout"],
                "name": fill(entry["session"], values),
                "prompt": fill(unlinked or prompts["withJournal"], values),
                "profile": entry.get("profile"),
            },
            "confirm": screen,
            "details": {
                "repository": repository,
                "number": number,
                "title": title,
                "url": node["url"],
                "head": head,
                "journal": journal.name if journal else "",
                "found_by": journal.found_by if journal else "",
                "reviews": [
                    {
                        "login": review.login,
                        "state": review.state,
                        "submitted_at": review.submitted_at,
                    }
                    for review in round_
                ],
            },
        }
        if journal is None and not unlinked:
            record["problem"] = problem(matched, number, head, title)
        found.append(record)
    return found


def main(config_path: Path, command: str) -> None:
    """Prints the items of one search; gh comes from PATH, logged in as Stan.
    What gh writes to standard error reaches the poll's journal, so a failed search says why.
    """
    repositories = json.loads(config_path.read_text())["repositories"]
    output = subprocess.run(
        [
            "gh",
            "api",
            "graphql",
            "-f",
            f"query={QUERY}",
            "-f",
            f"search={search_terms(list(repositories))}",
        ],
        check=True,
        stdout=subprocess.PIPE,
        text=True,
        timeout=60,
    ).stdout
    for record in to_items(
        json.loads(output), repositories, [command, "screen", "github-feedback"]
    ):
        print(json.dumps(record, ensure_ascii=False))
