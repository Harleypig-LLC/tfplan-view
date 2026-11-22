"""Render configs as a bordered table, one change per row.

::

    ┌────────┬─────────┬────────────────┬─────────────────────┬──────────────┐
    │ CONFIG │ ACTION  │ TYPE           │ ADDRESS             │ DETAIL       │
    ├────────┼─────────┼────────────────┼─────────────────────┼──────────────┤
    │ m      │ create  │ terraform_data │ terraform_data.a    │              │
    │ m      │ replace │ terraform_data │ terraform_data.b[0] │ (-/+) id, in │
    └────────┴─────────┴────────────────┴─────────────────────┴──────────────┘

``DETAIL`` is what the tree puts after a name: the change's flags in
parentheses, then the attributes an update or replace changes.

What is shown, and in what order, is :func:`tfplan_view.summary.table_rows`;
this module only lays it out. Detailed adds each change's known values on
lines of their own under its row, spanning the table's full width, with a
rule between changes.
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict

from tfplan_view.model import ConfigPlan
from tfplan_view.style import BOLD, DIM, RED_BOLD, Style
from tfplan_view.summary import (
    NO_CHANGE,
    GroupBy,
    Row,
    cut,
    display_width,
    encodable,
    known_values,
    summarize,
    table_rows,
    value_text,
)

HEADERS = ("CONFIG", "ACTION", "TYPE", "ADDRESS", "DETAIL")

_DETAIL = HEADERS.index("DETAIL")

# The columns that narrow to fit, detail first; the action never wraps.
_NARROWABLE = (_DETAIL, HEADERS.index("ADDRESS"), HEADERS.index("TYPE"), 0)

# No column is narrowed below this, or below its own natural width.
MIN_COLUMN = 10

# A first pass narrows no column below its longest unbreakable piece, so a
# word is cut only when the table cannot fit any other way; a piece longer
# than this does not hold its column that wide, except in the detail.
MAX_PIECE = 30

VALUE_INDENT = "  "
VALUE_CONTINUATION = "      "


# (edge, a row above, a row below): edge is "left", "inner" or "right".
Joint = tuple[str, bool, bool]


class Glyphs(BaseModel):
    """The border characters: lines, and the corners and junctions."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    horizontal: str
    vertical: str
    joints: dict[Joint, str]


def _box_joints() -> dict[Joint, str]:
    return {
        ("left", False, True): "┌",
        ("left", True, True): "├",
        ("left", True, False): "└",
        ("right", False, True): "┐",
        ("right", True, True): "┤",
        ("right", True, False): "┘",
        ("inner", False, True): "┬",
        ("inner", True, True): "┼",
        ("inner", True, False): "┴",
        ("inner", False, False): "─",
    }


UNICODE_TABLE = Glyphs(horizontal="─", vertical="│", joints=_box_joints())
ASCII_TABLE = Glyphs(
    horizontal="-", vertical="|", joints=dict.fromkeys(_box_joints(), "+")
)

# Every character the Unicode table can draw, for an encoding check.
UNICODE_TABLE_GLYPHS = "─│" + "".join(sorted(set(_box_joints().values())))


def render_table(
    configs: Sequence[ConfigPlan],
    *,
    group: GroupBy,
    detailed: bool,
    color: bool,
    ascii: bool = False,
    width: int | None = None,
    encoding: str | None = None,
) -> str:
    """The table for ``configs`` and the summary line, newline-terminated.

    With ``width`` set, columns narrow to fit it and their cells wrap onto
    continuation rows whose config cell is empty; with ``None`` nothing
    wraps and every change is one line. A table that cannot fit even with
    every column at :data:`MIN_COLUMN` runs past ``width``. Widths are
    terminal columns. With ``encoding`` set, what it cannot write is
    escaped (:func:`~tfplan_view.summary.encodable`) before anything is
    measured.
    """
    style = Style(color)
    glyphs = ASCII_TABLE if ascii else UNICODE_TABLE
    rows = table_rows(configs, group)

    lines: list[str] = []

    if rows:
        lines.extend(_table(rows, detailed, style, glyphs, width, encoding))
        lines.append("")

    lines.append(style.summary(summarize(configs), width=width, encoding=encoding))

    return "\n".join(lines) + "\n"


def _cells(row: Row, encoding: str | None) -> tuple[str, ...]:
    if row.status == "failed":
        action = "FAILED"

    elif row.status == "clean":
        action = NO_CHANGE

    else:
        assert row.action is not None
        action = row.action.value

    detail = ", ".join(row.changed)

    if row.flags:
        detail = f"({', '.join(row.flags)}) {detail}".rstrip()

    cells = (row.config, action, row.type, row.address, detail)

    return tuple(encodable(cell, encoding) for cell in cells)


def _action_code(row: Row) -> str | None:
    if row.status == "failed":
        return RED_BOLD

    if row.status == "clean":
        return DIM

    return None


def _values(row: Row, encoding: str | None) -> list[str]:
    if row.item is None:
        return []

    pairs = known_values(row.item.after, row.item.after_unknown)

    return [
        VALUE_INDENT
        + encodable(f"{path} = {value_text(v)}" if path else value_text(v), encoding)
        for path, v in pairs
    ]


def _table(
    rows: Sequence[Row],
    detailed: bool,
    style: Style,
    glyphs: Glyphs,
    width: int | None,
    encoding: str | None,
) -> list[str]:
    cells = [_cells(row, encoding) for row in rows]
    values = [_values(row, encoding) if detailed else [] for row in rows]

    widths = _widths(cells, width)
    widths = _fit_values(widths, values, width)
    span = _inner(widths)

    out = [
        _rule(widths, glyphs, above=None, below="cols"),
        _line(HEADERS, widths, glyphs, lambda i, text: style(text, BOLD)),
        _rule(widths, glyphs, above="cols", below="cols"),
    ]

    for i, (row, row_cells, row_values) in enumerate(
        zip(rows, cells, values, strict=True)
    ):
        if detailed and i:
            above = "span" if values[i - 1] else "cols"
            out.append(_rule(widths, glyphs, above=above, below="cols"))

        out.extend(_row_lines(row, row_cells, widths, glyphs, style))

        for text in row_values:
            for piece in _wrap_value(text, span if width else None):
                pad = " " * (span - display_width(piece))
                out.append(f"{glyphs.vertical} {piece}{pad} {glyphs.vertical}")

    last = "span" if values and values[-1] else "cols"
    out.append(_rule(widths, glyphs, above=last, below=None))

    return out


def _row_lines(
    row: Row,
    cells: tuple[str, ...],
    widths: list[int],
    glyphs: Glyphs,
    style: Style,
) -> list[str]:
    wrapped = [_wrap(text, w) for text, w in zip(cells, widths, strict=True)]
    height = max(len(lines) for lines in wrapped)
    code = _action_code(row)

    def paint(column: int, text: str) -> str:
        if column != 1:
            return text

        if row.action is not None:
            return style.action(row.action, text)

        return style(text, code)

    return [
        _line(
            tuple(lines[n] if n < len(lines) else "" for lines in wrapped),
            widths,
            glyphs,
            paint,
        )
        for n in range(height)
    ]


def _line(cells, widths, glyphs: Glyphs, paint) -> str:
    bar = glyphs.vertical
    parts = [
        paint(i, text) + " " * (w - display_width(text))
        for i, (text, w) in enumerate(zip(cells, widths, strict=True))
    ]

    return f"{bar} " + f" {bar} ".join(parts) + f" {bar}"


def _rule(
    widths: list[int], glyphs: Glyphs, *, above: str | None, below: str | None
) -> str:
    """A horizontal rule; ``above`` and ``below`` say what it meets.

    Each is ``"cols"`` (a row with column bars), ``"span"`` (a value line
    with none) or None (nothing: the top or bottom edge), and decide which
    junction each column boundary gets.
    """
    has_up, has_down = above is not None, below is not None
    joint = glyphs.joints[("inner", above == "cols", below == "cols")]
    fill = [glyphs.horizontal * (w + 2) for w in widths]

    return (
        glyphs.joints[("left", has_up, has_down)]
        + joint.join(fill)
        + glyphs.joints[("right", has_up, has_down)]
    )


def _inner(widths: list[int]) -> int:
    """The width a spanning line's text has between the outer bars."""
    return sum(widths) + 3 * (len(widths) - 1)


def _table_width(widths: list[int]) -> int:
    return _inner(widths) + 4


def _widths(cells: Sequence[tuple[str, ...]], width: int | None) -> list[int]:
    """Each column's width: its widest cell, narrowed to fit ``width``.

    The detail gives way first, if that alone keeps every address on one
    line without cutting a word in it. Otherwise the room is shared: the
    widest narrowable column gives up a column at a time, first down to its
    longest unbreakable piece and then down to :data:`MIN_COLUMN`.
    """
    natural = [
        max([len(header)] + [display_width(row[i]) for row in cells])
        for i, header in enumerate(HEADERS)
    ]

    if width is None or _table_width(natural) <= width:
        return natural

    pieces = [
        max([MIN_COLUMN] + [_longest_piece(row[i], MAX_PIECE) for row in cells])
        for i in range(len(HEADERS))
    ]

    # An attribute name is not capped: the detail cuts no word, however
    # long, while another column can still give way.
    pieces[_DETAIL] = max(
        [MIN_COLUMN] + [_longest_piece(row[_DETAIL], None) for row in cells]
    )
    floors = (pieces, [MIN_COLUMN] * len(HEADERS))

    detail_only = _narrow(natural, width, (pieces,), (_DETAIL,))

    if _table_width(detail_only) <= width:
        return detail_only

    return _narrow(natural, width, floors, _NARROWABLE)


def _narrow(
    widths: list[int],
    width: int,
    floors: Sequence[Sequence[int]],
    columns: Sequence[int],
) -> list[int]:
    widths = list(widths)

    for floor in floors:
        while _table_width(widths) > width:
            room = [c for c in columns if widths[c] > min(floor[c], widths[c])]

            if not room:
                break

            # Ties go to the earliest in ``columns``: the detail before the
            # address.
            widest = max(room, key=lambda c: (widths[c], -columns.index(c)))
            widths[widest] -= 1

    return widths


def _longest_piece(text: str, cap: int | None) -> int:
    longest = max((display_width(p.rstrip()) for p in _pieces(text)), default=0)

    return longest if cap is None else min(longest, cap)


def _fit_values(
    widths: list[int], values: Sequence[list[str]], width: int | None
) -> list[int]:
    """Widen the last column so value lines fit, as far as ``width`` allows."""
    longest = max(
        (display_width(text) for lines in values for text in lines), default=0
    )
    need = longest - _inner(widths)

    if width is not None:
        need = min(need, width - _table_width(widths))

    if need > 0:
        widths = [*widths[:-1], widths[-1] + need]

    return widths


def _pieces(text: str) -> list[str]:
    """``text`` split after each space, and after each dot between parts.

    A dot inside an index (``["b.example"]``) is part of a key, so it is no
    break; a quote opens and closes a key. ``text`` is
    :func:`~tfplan_view.summary.printable` output, which doubles every
    backslash, so the address's own escape (``\\"`` in a key) arrives as a
    pair and escapes the character after it; a lone backslash is one of
    printable's escapes (``\\n``, ``\\x9b``), and escapes only itself.
    """
    pieces: list[str] = []
    start = depth = 0
    quoted = escaped = False
    i = 0

    while i < len(text):
        char = text[i]

        if escaped:
            # An escaped backslash is itself a doubled pair.
            escaped = False

            if text.startswith("\\\\", i):
                i += 1

        elif text.startswith("\\\\", i):
            # One backslash of the address's own: it escapes what follows.
            escaped = True
            i += 1

        elif char == "\\":
            # One of printable's escapes; what follows is its letter.
            i += 1

        elif char == '"':
            quoted = not quoted

        elif quoted:
            pass

        elif char == "[":
            depth += 1

        elif char == "]":
            depth = max(depth - 1, 0)

        elif char == " " or (char == "." and not depth):
            pieces.append(text[start : i + 1])
            start = i + 1

        i += 1

    if start < len(text):
        pieces.append(text[start:])

    return pieces


def _wrap(text: str, width: int) -> list[str]:
    """``text`` broken at :func:`_pieces` into lines of at most ``width``.

    A piece longer than ``width`` with no break in it is cut.
    """
    if display_width(text) <= width:
        return [text]

    lines: list[str] = []
    line = ""

    for piece in _pieces(text):
        while display_width(piece.rstrip()) > width:
            if line:
                lines.append(line.rstrip())
                line = ""

            head, piece = cut(piece, width)
            lines.append(head)

        if line and display_width(line + piece.rstrip()) > width:
            lines.append(line.rstrip())
            line = ""

        line += piece

    if line:
        lines.append(line.rstrip())

    return lines


def _wrap_value(text: str, width: int | None) -> list[str]:
    """A value line cut to ``width``, continuations indented past the path.

    Values are opaque (a hash, a quoted string), so they are cut at the
    width rather than at a character that might be part of the value.
    """
    if width is None or display_width(text) <= width:
        return [text]

    room = max(width - len(VALUE_CONTINUATION), 1)
    head, rest = cut(text, width)
    lines = [head]

    while rest:
        head, rest = cut(rest, room)
        lines.append(VALUE_CONTINUATION + head)

    return lines
