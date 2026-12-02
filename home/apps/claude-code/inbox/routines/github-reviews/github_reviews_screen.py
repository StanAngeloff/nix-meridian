"""The confirmation screen of a review request: the pull request, its description, the profile and the session's name.

Its frame and keys are every screen's (screen.py);
the rest is the pull request as the github-reviews routine left it in the item's details (github_reviews.py):
the repository and number, the title, the author, when it was opened, its size and branches, its link,
and its description rendered from Markdown.
An sc- story in the title or the branch links as in the navigator (links.py).
"""

import draw
import items
import screen

ADDED = "#5faf5f"
REMOVED = "#d75f5f"


class ReviewScreen(screen.Screen):
    def start_label(self) -> str:
        return "resume" if self.session.get("state") == "past" else "start review"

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
        c.put(draw.TRUNK_X, y, "│", draw.DIMMER)
        x = c.put(draw.CONTENT_X, y, f"@{pr.get('author', '')}", draw.STATUS_FG)
        opened = items.timestamp(pr.get("created_at"))
        if opened:
            x = c.put(x, y, f" · {opened.astimezone():%-d %b %H:%M}", draw.DIM)
        x = c.put(x, y, " · ", draw.DIM)
        x = c.put(x, y, f"+{pr.get('additions', 0)}", ADDED)
        x = c.put(x, y, " ", draw.DIM)
        x = c.put(x, y, f"−{pr.get('deletions', 0)}", REMOVED)
        files = pr.get("changed_files", 0)
        x = c.put(x, y, f" · {files} file{'s' if files != 1 else ''} · ", draw.DIM)
        branches = f"{pr.get('head', '')} → {pr.get('base', '')}"
        c.put_fitted(x, y, branches, c.cols - x - 1, draw.DIM)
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
        return screen.markdown_lines(self.item.get("body") or "", width)


def main() -> None:
    screen.main(ReviewScreen)
