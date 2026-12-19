"""ANSI colour, and the summary line, shared by the tree and the table."""

from __future__ import annotations

import re

from tfplan_view.model import Action
from tfplan_view.summary import (
    SUMMARY_PREFIX,
    Counts,
    Summary,
    display_width,
    encodable,
)

RESET = "\x1b[0m"

_ESCAPE = re.compile(r"\x1b\[[0-9;]*m")

# Where the summary line may break: after the separator between segments.
SUMMARY_SEPARATOR = "; "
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

    def counts(self, counts: Counts, outputs: bool = True) -> str:
        return " ".join(
            self(text, ACTION_COLOURS[action] if action else None)
            for action, text in counts.tokens(outputs)
        )

    def summary(
        self,
        summary: Summary,
        *,
        width: int | None = None,
        encoding: str | None = None,
    ) -> str:
        """The summary line, its failed segment red when any config failed.

        With ``width`` set it breaks after a ``;`` to fit, continuation lines
        indented under the first segment; a segment longer than the room
        stays whole. The result holds no trailing newline.
        """
        failed, changed, clean = (encodable(p, encoding) for p in summary.parts())

        if summary.failed:
            failed = self(failed, RED_BOLD)

        line = summary.line((failed, changed, clean))

        if width is None or visible_width(line) <= width:
            return line

        # Built from the segments, not split from the line: a config name may
        # itself hold "; ".
        indent = " " * len(SUMMARY_PREFIX)
        pieces = [SUMMARY_PREFIX + failed, changed, clean]
        lines: list[str] = []
        current = pieces[0]

        for piece in pieces[1:]:
            joined = current + SUMMARY_SEPARATOR + piece

            if visible_width(joined) > width:
                lines.append(current + SUMMARY_SEPARATOR.rstrip())
                current = indent + piece

            else:
                current = joined

        lines.append(current)

        return "\n".join(lines)


def visible_width(text: str) -> int:
    """The terminal columns ``text`` takes once its colour codes are gone."""
    return display_width(_ESCAPE.sub("", text))
