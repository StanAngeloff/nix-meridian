"""The confirmation screen of a review round on Stan's own pull request: the round's verdicts, the journal and the prompt.

Its frame and keys are every screen's (screen.py), the session's warning of another round still open included;
the rest is the pull request as the github-feedback routine left it in the item's details (github_feedback.py):
the repository and number, the title, each reviewer's latest review, the journal and what named it, the link,
then the prompt the session starts with. What the reviews say is left to the session.
"""

import textwrap

import draw
import items
import screen

ADDED = "#5faf5f"
REMOVED = "#d75f5f"
# Each verdict's mark and colour on a reviewer's line.
MARKS = {
    "APPROVED": ("✓", ADDED),
    "CHANGES_REQUESTED": ("✗", REMOVED),
    "COMMENTED": ("•", draw.TEXT),
}
WORDS = {
    "APPROVED": "approved",
    "CHANGES_REQUESTED": "requested changes",
    "COMMENTED": "commented",
}


class FeedbackScreen(screen.Screen):
    def draw_item_row(self, c: draw.Canvas, y: int) -> None:
        x = c.put(draw.TRUNK_X, y, "╷", draw.DIMMER)
        x = c.put(draw.CONTENT_X, y, self.item.get("repository", "") + " ", draw.DIM)
        c.put(x, y, f"#{self.item.get('number', '')}", draw.TERMINAL_FG, bold=True)

    def draw_body(self, c: draw.Canvas, y: int, width: int) -> int:
        pr = self.item
        c.put(draw.TRUNK_X, y, "│", draw.DIMMER)
        c.put_fitted(
            draw.CONTENT_X, y, pr.get("title", ""), width, draw.TERMINAL_FG, bold=True
        )
        y += 1
        for review in pr.get("reviews") or []:
            c.put(draw.TRUNK_X, y, "│", draw.DIMMER)
            mark, colour = MARKS.get(review.get("state"), ("•", draw.TEXT))
            x = c.put(draw.CONTENT_X, y, f"{mark} ", colour, bold=True)
            x = c.put(x, y, f"@{review.get('login', '')}", draw.STATUS_FG)
            x = c.put(x, y, f" {WORDS.get(review.get('state'), '')}", draw.TEXT)
            submitted = items.timestamp(review.get("submitted_at"))
            if submitted:
                c.put(x, y, f" · {submitted.astimezone():%-d %b %H:%M}", draw.DIM)
            y += 1
        c.put(draw.TRUNK_X, y, "│", draw.DIMMER)
        x = c.put(draw.CONTENT_X, y, "journal ", draw.DIM)
        x = c.put(x, y, pr.get("journal") or "none", draw.TEXT)
        if pr.get("found_by"):
            c.put_fitted(x, y, f" · from {pr['found_by']}", c.cols - x - 1, draw.DIM)
        elif not pr.get("journal"):
            # Offered without one (prompts.withoutJournal): its prompt asks the session to look.
            c.put_fitted(
                x,
                y,
                " · the session looks for work that mentions it",
                c.cols - x - 1,
                draw.DIM,
            )
        y += 1
        c.put(draw.TRUNK_X, y, "│", draw.DIMMER)
        url = pr.get("url", "")
        c.put(
            draw.CONTENT_X,
            y,
            draw.fit(url, width),
            draw.DIM,
            urls=[url] * len(url),
            underline=draw.DIMMER,
        )
        y += 1
        c.put(draw.TRUNK_X, y, "│", draw.DIMMER)
        return y + 1

    def scrolling(self, width: int) -> list:
        """The prompt the session starts with, wrapped to the width."""
        return [
            [(character, draw.DIM, draw.TERMINAL_BG, False, "") for character in line]
            for line in textwrap.wrap(self.session.get("prompt", ""), max(width, 20))
        ]


def main() -> None:
    screen.main(FeedbackScreen)
