"""The github-reviews routine: pull requests waiting on Stan's review, as inbox items (items.py), from one GitHub search.

The search is GitHub's own `review-requested:@me`:
open pull requests in the watched repositories with a review requested from him or from a team he is in, drafts left out.
Each becomes an item keyed owner/name#number.
Its revision is the latest of those requests, so one asked for again is offered again,
and its answer is when he last put 👀 on the description, as the review-pr skill does when it starts.
The item carries what its confirmation screen shows (github_reviews_screen.py): the pull request as it was at this poll.
Each watched repository's entry (entries/<owner>--<name>.nix) gives the session's checkout, name, prompt and profile,
{{repository}} and {{number}} filled in as the schedule fills {{output}} and {{run}}.
"""

import json
import subprocess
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
        createdAt
        additions
        deletions
        changedFiles
        headRefName
        baseRefName
        author { login }
        repository { nameWithOwner }
        reactions(content: EYES, last: 50) { nodes { createdAt user { login } } }
        timelineItems(itemTypes: [REVIEW_REQUESTED_EVENT], last: 50) {
          nodes {
            ... on ReviewRequestedEvent {
              createdAt
              requestedReviewer { __typename ... on User { login } }
            }
          }
        }
      }
    }
  }
}
"""


def search_terms(repositories: list[str]) -> str:
    return " ".join(
        ["is:pr", "is:open", "review-requested:@me", "-is:draft"]
        + [f"repo:{repository}" for repository in repositories]
    )


def fill(template: str, repository: str, number: int) -> str:
    """{{repository}} and {{number}} filled in, as the schedule fills {{output}} and {{run}}; other text stays as written."""
    return template.replace("{{repository}}", repository).replace(
        "{{number}}", str(number)
    )


def to_items(response: dict, repositories: dict, screen: list[str]) -> list[dict]:
    """The search's pull requests as items. A request counts when it named Stan or a team:
    the search already found a request pending for him, and which teams he is in is not worth a query.
    With no such event, as for reviewers a pull request was opened with, the request is as old as the pull request.
    """
    data = response["data"]
    login = data["viewer"]["login"]

    def for_stan(event: dict) -> bool:
        reviewer = event.get("requestedReviewer") or {}
        return reviewer.get("__typename") == "Team" or reviewer.get("login") == login

    found = []
    for node in data["search"]["nodes"]:
        if not node:
            continue
        repository = node["repository"]["nameWithOwner"]
        entry = repositories.get(repository)
        if entry is None:
            continue
        number = node["number"]
        requests = [
            event["createdAt"]
            for event in node["timelineItems"]["nodes"]
            if event and for_stan(event)
        ]
        eyes = [
            reaction["createdAt"]
            for reaction in node["reactions"]["nodes"]
            if (reaction.get("user") or {}).get("login") == login
        ]
        author = (node.get("author") or {}).get("login", "")
        key = f"{repository}#{number}"
        found.append(
            {
                "key": key,
                "title": node["title"],
                "revision": max(
                    requests, key=items.timestamp, default=node["createdAt"]
                ),
                "answered_at": max(eyes, key=items.timestamp, default=None),
                "heading": "Review requested",
                "summary": f"{key} · @{author}",
                "label": f"review request #{number}",
                "icon": "pull-request",
                "session": {
                    "checkout": entry["checkout"],
                    "name": fill(entry["session"], repository, number),
                    "prompt": fill(entry["prompt"], repository, number),
                    "profile": entry.get("profile"),
                },
                "confirm": screen,
                "details": {
                    "repository": repository,
                    "number": number,
                    "title": node["title"],
                    "author": author,
                    "created_at": node["createdAt"],
                    "additions": node["additions"],
                    "deletions": node["deletions"],
                    "changed_files": node["changedFiles"],
                    "head": node["headRefName"],
                    "base": node["baseRefName"],
                    "url": node["url"],
                    "body": node.get("body") or "",
                },
            }
        )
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
        json.loads(output), repositories, [command, "screen", "github-reviews"]
    ):
        print(json.dumps(record, ensure_ascii=False))
