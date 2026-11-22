"""ANSI colour shared by the text renderers (the tree and the table)."""

from __future__ import annotations

from tfplan_view.model import Action
from tfplan_view.summary import Counts, Summary

RESET = "\x1b[0m"
BOLD = "1"
DIM = "2"
RED_BOLD = "1;31"

ACTION_COLOURS = {
    Action.CREATE: "32",
    Action.UPDATE: "33",
    Action.REPLACE: "35",
    Action.DELETE: "31",
    Action.MOVE: "36",
    Action.IMPORT: "36",
    Action.FORGET: "34",
    Action.OTHER: "37",
}


class Style:
    """Wraps text in an SGR code, or returns it unchanged without colour."""

    def __init__(self, color: bool) -> None:
        self.color = color

    def __call__(self, text: str, code: str | None) -> str:
        if not self.color or not code or not text:
            return text

        return f"\x1b[{code}m{text}{RESET}"

    def action(self, action: Action, text: str | None = None) -> str:
        return self(action.value if text is None else text, ACTION_COLOURS[action])

    def counts(self, counts: Counts) -> str:
        return " ".join(
            self(text, ACTION_COLOURS[action] if action else None)
            for action, text in counts.tokens()
        )

    def summary(self, summary: Summary) -> str:
        """The summary line, its failed segment red when any config failed."""
        failed, changed, clean = summary.parts()

        if summary.failed:
            failed = self(failed, RED_BOLD)

        return summary.line((failed, changed, clean))
