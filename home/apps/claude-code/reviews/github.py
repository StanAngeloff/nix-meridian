"""The pull requests waiting on Stan's review, from one GitHub search through gh.

The search is GitHub's own `review-requested:@me`:
open pull requests in the watched repositories with a review requested from him or from a team he is in, drafts left out.
Each comes back with what poll.py decides on:
when the latest of those requests was made, and when he last put 👀 on the description.
"""

import json
import subprocess
from dataclasses import dataclass
from datetime import datetime

QUERY = """
query($search: String!) {
  viewer { login }
  search(type: ISSUE, first: 50, query: $search) {
    nodes {
      ... on PullRequest {
        number
        title
        url
        createdAt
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


@dataclass(frozen=True)
class PullRequest:
    repository: str  # owner/name
    number: int
    title: str
    url: str
    author: str
    requested_at: datetime  # the latest review request for Stan or one of his teams
    eyes_at: datetime | None  # when Stan put 👀 on the description, if he has

    @property
    def reference(self) -> str:
        return f"{self.repository}#{self.number}"


def search_terms(repositories: list[str]) -> str:
    return " ".join(
        ["is:pr", "is:open", "review-requested:@me", "-is:draft"]
        + [f"repo:{repository}" for repository in repositories]
    )


def timestamp(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def parse(response: dict) -> list[PullRequest]:
    """The search's pull requests. A request counts when it named Stan or a team:
    the search already found a request pending for him, and which teams he is in is not worth a query.
    With no such event, as for reviewers a pull request was opened with, the request is as old as the pull request.
    """
    data = response["data"]
    login = data["viewer"]["login"]

    def for_stan(event: dict) -> bool:
        reviewer = event.get("requestedReviewer") or {}
        return reviewer.get("__typename") == "Team" or reviewer.get("login") == login

    pulls = []
    for node in data["search"]["nodes"]:
        if not node:
            continue
        requests = [
            timestamp(event["createdAt"])
            for event in node["timelineItems"]["nodes"]
            if event and for_stan(event)
        ]
        eyes = [
            timestamp(reaction["createdAt"])
            for reaction in node["reactions"]["nodes"]
            if (reaction.get("user") or {}).get("login") == login
        ]
        pulls.append(
            PullRequest(
                repository=node["repository"]["nameWithOwner"],
                number=node["number"],
                title=node["title"],
                url=node["url"],
                author=(node.get("author") or {}).get("login", ""),
                requested_at=max(requests, default=timestamp(node["createdAt"])),
                eyes_at=max(eyes, default=None),
            )
        )
    return pulls


def fetch(gh: str, repositories: list[str]) -> list[PullRequest]:
    output = subprocess.run(
        [
            gh,
            "api",
            "graphql",
            "-f",
            f"query={QUERY}",
            "-f",
            f"search={search_terms(repositories)}",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    ).stdout
    return parse(json.loads(output))


def view(gh: str, reference: str) -> dict:
    """One pull request in full, for the picker."""
    repository, number = reference.split("#")
    fields = "number,title,author,body,additions,deletions,changedFiles,url,createdAt,headRefName,baseRefName"
    output = subprocess.run(
        [gh, "pr", "view", number, "--repo", repository, "--json", fields],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    ).stdout
    pr = json.loads(output)
    pr["repository"] = repository
    return pr
