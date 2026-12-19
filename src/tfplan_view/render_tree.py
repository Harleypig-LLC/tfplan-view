"""Render configs as a tree, each address a path into one object.

Compact (the default) shows each change at the top-level module call, its
key and one level more, with the actions it rolls up::

    servers  +6 ~1
    └── hosts
        ├── "a.example"
        │   └── instance  (update)
        └── "b.example"
            ├── boot_disk  (create)
            └── firewall  (create)

A node that rolls up several changes counts them, as ``(create`` followed
by a multiplication sign and the count.

Detailed hangs the values under each change. Output changes are left out
of the tree unless asked for, and so is their count on each line, though
the summary line counts them either way; shown, they come last, under a
dimmed ``output changes`` branch set apart from the resources above it by
a line of the parent's own connector. What
a node is, and what it shows, is :mod:`tfplan_view.object_tree`'s; this
module only draws it.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from tfplan_view.model import ConfigPlan
from tfplan_view.object_tree import (
    ARROW,
    ASCII_ARROW,
    TIMES,
    Node,
    Tag,
    crowded_instances,
    note_text,
    object_tree,
    tag_runs,
)
from tfplan_view.style import BOLD, DIM, RED_BOLD, Style
from tfplan_view.style import visible_width as _visible
from tfplan_view.summary import (
    NO_CHANGE,
    OUTPUT_CHANGES_ONLY,
    Bucket,
    Counts,
    Group,
    GroupBy,
    encodable,
    group_configs,
    printable,
    summarize,
    tree_order,
)

# (branch, last branch, continuation, last continuation)
UNICODE_GLYPHS = ("├── ", "└── ", "│   ", "    ")
ASCII_GLYPHS = ("|-- ", "`-- ", "|   ", "    ")

GAP = "  "

# What --ascii draws for the multiplication sign of a count.
ASCII_TIMES = "x"

# The width lines wrap to when the caller names none.
DEFAULT_WIDTH = 80

# Where a node's parenthesised part may break: after the separator between
# two tags or two flags, or after a flag's colon.
_BREAK = re.compile(r"(?<=[,;:] )")


def render_tree(
    configs: Sequence[ConfigPlan],
    *,
    group: GroupBy,
    detailed: bool,
    color: bool,
    outputs: bool = False,
    ascii: bool = False,
    width: int | None = DEFAULT_WIDTH,
    encoding: str | None = None,
) -> str:
    """The tree for ``configs`` and the summary line, newline-terminated.

    ``outputs`` false leaves the ``output changes`` branch out, and the
    ``outputs=N`` count off every line but the summary line; a line whose
    only changes are outputs then reads ``output changes only``.

    A node's parenthesised part that would run past ``width`` terminal
    columns wraps at its separators, its continuation lines indented under
    the opening parenthesis, and so does the summary line, after a ``;``.
    A node's label and a value never wrap, and a part longer than the room
    left stays whole. ``None`` wraps nothing. With ``encoding``
    set, what it cannot write is escaped
    (:func:`~tfplan_view.summary.encodable`) before anything is measured.
    """
    style = Style(color)
    glyphs = ASCII_GLYPHS if ascii else UNICODE_GLYPHS
    times, arrow = (ASCII_TIMES, ASCII_ARROW) if ascii else (TIMES, ARROW)
    crowded = {c.name: crowded_instances(c.changes) for c in configs}

    lines: list[str] = []

    for top in group_configs(tree_order(configs), group):
        label, children = _group_node(top, detailed, outputs, style, crowded, arrow)
        lines.append(encodable(label, encoding))
        _draw(children, "", glyphs, style, times, width, encoding, lines)

    if lines:
        lines.append("")

    lines.append(style.summary(summarize(configs), width=width, encoding=encoding))

    return "\n".join(lines) + "\n"


def _draw(
    nodes: Sequence[Node],
    prefix: str,
    glyphs: tuple[str, ...],
    style: Style,
    times: str,
    width: int | None,
    encoding: str | None,
    out: list[str],
) -> None:
    branch, last_branch, cont, last_cont = glyphs

    for i, node in enumerate(nodes):
        last = i == len(nodes) - 1
        below = prefix + (last_cont if last else cont)

        # A line holding only the parent's column opens a gap above the
        # output changes, where there is anything above them to set apart.
        if node.outputs and i:
            out.append(encodable((prefix + cont).rstrip(), encoding))

        label = style(node.label, DIM) if node.outputs else node.label
        # Escape codes are ASCII, so escaping a styled line leaves its
        # colour intact.
        head = encodable(prefix + (last_branch if last else branch) + label, encoding)
        tags = _tags(node.tags, style, times)
        part = encodable(_join(tags, note_text(node.note)), encoding)

        if part:
            head += GAP if node.label else ""
            indent = below + " " * (_visible(head) - _visible(below) + 1)
            out.extend(_wrap(head, part, indent, width))

        else:
            out.append(head)

        _draw(node.children, below, glyphs, style, times, width, encoding, out)


def _wrap(head: str, part: str, indent: str, width: int | None) -> list[str]:
    """``head + part`` broken at ``part``'s separators to fit ``width``."""
    if width is None:
        return [(head + part).rstrip()]

    lines: list[str] = []
    line = head

    for piece in _BREAK.split(part):
        if line not in (head, indent) and _visible(line + piece.rstrip()) > width:
            lines.append(line.rstrip())
            line = indent

        line += piece

    lines.append(line.rstrip())

    return lines


def _join(*parts: str) -> str:
    return GAP.join(part for part in parts if part)


def _tags(tags: Sequence[Tag], style: Style, times: str) -> str:
    return "".join(
        style.action(action, text) if action else text
        for text, action in tag_runs(tags, times)
    )


def _group_node(
    top: Group,
    detailed: bool,
    show_outputs: bool,
    style: Style,
    crowded: dict[str, set[tuple[object, ...]]],
    arrow: str,
) -> tuple[str, list[Node]]:
    if top.kind == "config":
        name = style(printable(top.label), BOLD)

        if top.failed:
            return _join(name, style("FAILED: did not plan", RED_BOLD)), []

        if top.clean:
            return _join(name, style(NO_CHANGE, DIM)), []

        changes = tuple(c for b in top.buckets for c in b.changes)
        outputs = (
            tuple(o for b in top.buckets for o in b.outputs) if show_outputs else ()
        )
        children = object_tree(
            changes,
            outputs,
            crowded=crowded[top.label],
            detailed=detailed,
            arrow=arrow,
        )

        return _join(name, _counts(top.counts, show_outputs, style)), children

    action = top.buckets[0].action
    children = [
        _bucket_node(b, detailed, show_outputs, style, crowded, arrow)
        for b in top.buckets
    ]

    counts = _counts(top.counts, show_outputs, style)

    return _join(style.action(action), counts), children


def _bucket_node(
    bucket: Bucket,
    detailed: bool,
    show_outputs: bool,
    style: Style,
    crowded: dict[str, set[tuple[object, ...]]],
    arrow: str,
) -> Node:
    name = style(printable(bucket.config), BOLD)
    label = _join(name, _counts(bucket.counts, show_outputs, style))
    children = object_tree(
        bucket.changes,
        bucket.outputs if show_outputs else (),
        crowded=crowded[bucket.config],
        detailed=detailed,
        with_action=False,
        arrow=arrow,
    )

    return Node(label=label, children=children)


def _counts(counts: Counts, show_outputs: bool, style: Style) -> str:
    """A line's counts, ``outputs=N`` among them only while outputs are
    shown."""
    text = style.counts(counts, show_outputs)

    if not text and counts.outputs:
        return style(OUTPUT_CHANGES_ONLY, DIM)

    return text
