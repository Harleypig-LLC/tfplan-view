"""Render configs as a compact tree, nested by group and module address.

Compact (the default) lists each module level's resources in brackets on
that level's line::

    servers  +6 ~1
    ├── create
    │   └── hosts
    │       └── b.example  [boot_disk, firewall, instance]
    └── update
        └── hosts
            └── a.example  [instance: input, output]

Detailed puts each resource on a line of its own, with its known planned
values under it. What is shown, and in what order, is
:mod:`tfplan_view.summary`'s; this module only lays it out.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from tfplan_view.model import Action, ConfigPlan
from tfplan_view.summary import (
    Bucket,
    Counts,
    Entry,
    Group,
    GroupBy,
    PathNode,
    group_configs,
    known_values,
    printable,
    summarize,
    value_text,
)

# (branch, last branch, continuation, last continuation)
UNICODE_GLYPHS = ("├── ", "└── ", "│   ", "    ")
ASCII_GLYPHS = ("|-- ", "`-- ", "|   ", "    ")

GAP = "  "

# The width brackets wrap to when the caller names none.
DEFAULT_WIDTH = 80

# Where a bracket may break: after the separator between entries, between
# an entry's attributes, or after its name's colon.
_BREAK = re.compile(r"(?<=[,;:] )")
_ESCAPE = re.compile(r"\x1b\[[0-9;]*m")

_RESET = "\x1b[0m"
_BOLD = "1"
_DIM = "2"
_RED_BOLD = "1;31"

_ACTION_COLOURS = {
    Action.CREATE: "32",
    Action.UPDATE: "33",
    Action.REPLACE: "35",
    Action.DELETE: "31",
    Action.MOVE: "36",
    Action.IMPORT: "36",
    Action.FORGET: "34",
    Action.OTHER: "37",
}

# A drawn node: its label, the bracket that follows it (or ""), its children.
_Node = tuple[str, str, list["_Node"]]


class _Style:
    def __init__(self, color: bool) -> None:
        self.color = color

    def __call__(self, text: str, code: str | None) -> str:
        if not self.color or not code or not text:
            return text

        return f"\x1b[{code}m{text}{_RESET}"

    def action(self, action: Action) -> str:
        return self(action.value, _ACTION_COLOURS[action])

    def counts(self, counts: Counts) -> str:
        return " ".join(
            self(text, _ACTION_COLOURS[action] if action else None)
            for action, text in counts.tokens()
        )


def render_tree(
    configs: Sequence[ConfigPlan],
    *,
    group: GroupBy,
    detailed: bool,
    color: bool,
    ascii: bool = False,
    width: int = DEFAULT_WIDTH,
) -> str:
    """The tree for ``configs`` and the summary line, newline-terminated.

    A bracket that would run past ``width`` columns wraps, its continuation
    lines indented under the bracket. Nothing else wraps; an entry longer
    than the room left stays whole.
    """
    style = _Style(color)
    glyphs = ASCII_GLYPHS if ascii else UNICODE_GLYPHS

    lines: list[str] = []

    for top in group_configs(configs, group):
        label, _, children = _group_node(top, detailed, style)
        lines.append(label)
        _draw(children, "", glyphs, width, lines)

    if lines:
        lines.append("")

    lines.append(_summary_line(configs, style))

    return "\n".join(lines) + "\n"


def _draw(
    nodes: list[_Node],
    prefix: str,
    glyphs: tuple[str, ...],
    width: int,
    out: list[str],
) -> None:
    branch, last_branch, cont, last_cont = glyphs

    for i, (label, bracket, children) in enumerate(nodes):
        last = i == len(nodes) - 1
        below = prefix + (last_cont if last else cont)
        head = prefix + (last_branch if last else branch) + label

        if bracket:
            head += GAP
            indent = below + " " * (_visible(head) - len(below) + 1)
            out.extend(_wrap(head, bracket, indent, width))

        else:
            out.append(head)

        _draw(children, below, glyphs, width, out)


def _visible(text: str) -> int:
    return len(_ESCAPE.sub("", text))


def _wrap(head: str, bracket: str, indent: str, width: int) -> list[str]:
    """``head + bracket`` broken at separators to fit ``width``."""
    lines: list[str] = []
    line = head

    for piece in _BREAK.split(bracket):
        if line not in (head, indent) and _visible(line + piece.rstrip()) > width:
            lines.append(line.rstrip())
            line = indent

        line += piece

    lines.append(line.rstrip())

    return lines


def _join(*parts: str) -> str:
    return GAP.join(part for part in parts if part)


def _group_node(top: Group, detailed: bool, style: _Style) -> _Node:
    if top.kind == "config":
        name = style(printable(top.label), _BOLD)

        if top.failed:
            return _join(name, style("FAILED: did not plan", _RED_BOLD)), "", []

        if top.clean:
            return _join(name, style("clean", _DIM)), "", []

        children = [
            _bucket_node(style.action(b.action), b, detailed, style)
            for b in top.buckets
        ]

        return _join(name, style.counts(top.counts)), "", children

    action = top.buckets[0].action
    children = [
        _bucket_node(
            _join(style(printable(b.config), _BOLD), style.counts(b.counts)),
            b,
            detailed,
            style,
        )
        for b in top.buckets
    ]

    return _join(style.action(action), style.counts(top.counts)), "", children


def _bucket_node(label: str, bucket: Bucket, detailed: bool, style: _Style) -> _Node:
    return _path_node(label, bucket.tree(), detailed, style)


def _path_node(label: str, node: PathNode, detailed: bool, style: _Style) -> _Node:
    children = [
        _path_node(child.label, child, detailed, style) for child in node.children
    ]

    if detailed:
        return label, "", [_entry_node(entry) for entry in node.entries] + children

    return label, _bracket(node.entries), children


def _bracket(entries: Sequence[Entry]) -> str:
    if not entries:
        return ""

    # An entry's own flags and attributes are comma-separated, so entries
    # are told apart by semicolons whenever any entry carries either.
    sep = "; " if any(e.flags or e.changed for e in entries) else ", "

    return "[" + sep.join(entry.label() for entry in entries) + "]"


def _entry_node(entry: Entry) -> _Node:
    values = known_values(entry.item.after, entry.item.after_unknown)

    return (
        entry.label(),
        "",
        [
            (f"{path} = {value_text(value)}" if path else value_text(value), "", [])
            for path, value in values
        ],
    )


def _summary_line(configs: Sequence[ConfigPlan], style: _Style) -> str:
    summary = summarize(configs)
    failed, changed, clean = summary.parts()

    if summary.failed:
        failed = style(failed, _RED_BOLD)

    return summary.line((failed, changed, clean))
