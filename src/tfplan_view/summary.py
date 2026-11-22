"""Grouping, counting and labelling shared by every renderer.

The tree (#4), the table (#6) and the interactive interface (#8) all show
the same thing in different layouts, so everything that decides *what* is
shown lives here and is layout-free:

* :func:`group_configs` splits the configs into :class:`Group` objects,
  by config then action or by action then config, each holding
  :class:`Bucket` objects (one config's changes for one action).
* :meth:`Bucket.tree` nests a bucket's changes by module address into
  :class:`PathNode` objects, each holding labelled :class:`Entry` objects.
* :class:`Counts` and :class:`Summary` give the per-config counts and the
  final line naming failed and no-change configs.
* :func:`tree_order` puts the configs in the order a tree lists them.
* :func:`table_rows` flattens the groups into one :class:`Row` per change,
  sorted by group, then by address, for a layout with no nesting.
* :func:`known_values` flattens a planned value into the ``path = value``
  pairs the detailed view shows, dropping empty and unknown values.
* :func:`masking_lines` lists what the model masked and why, for
  ``--explain-masking``.
* :func:`printable` makes plan-derived text safe to write to a terminal,
  :func:`encodable` escapes what an output encoding cannot write, and
  :func:`display_width` measures text in terminal columns.

Everything here reads the masked model only, so nothing it returns can
hold a secret the model did not already mask.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, JsonValue

from tfplan_view.model import (
    Action,
    Change,
    ConfigPlan,
    Masked,
    MaskNote,
    Origin,
    OutputChange,
)

GroupBy = Literal["config", "action"]

# The state a config that planned with nothing to apply is shown in.
NO_CHANGE = "no change"

# The order actions are listed in, under a config and at the top level.
ACTION_ORDER: tuple[Action, ...] = (
    Action.CREATE,
    Action.UPDATE,
    Action.REPLACE,
    Action.DELETE,
    Action.MOVE,
    Action.IMPORT,
    Action.FORGET,
    Action.OTHER,
)

# Count prefixes for the four actions every Terraform user reads at a
# glance; the rest are spelt out as ``move=1``.
COUNT_SYMBOLS: dict[Action, str] = {
    Action.CREATE: "+",
    Action.UPDATE: "~",
    Action.REPLACE: "-/+",
    Action.DELETE: "-",
}

OUTPUT_PREFIX = "output."

SUMMARY_PREFIX = "Summary: "

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")

# A module key shown bare: anything else is quoted, so a key holding a space,
# a bracket or a quote cannot be mistaken for structure.
_BARE_KEY = re.compile(r"[A-Za-z0-9_.:@/-]+")


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# --- terminal safety -------------------------------------------------------


def printable(text: str) -> str:
    """``text`` with every control, format and surrogate character escaped.

    Plan values, keys and addresses are arbitrary strings; written raw, a
    newline would forge a tree line and an escape sequence would drive the
    terminal. That covers C0 and C1 controls (``\\x9b`` is a CSI on some
    terminals), bidirectional overrides and lone surrogates. A backslash is
    doubled, so an escape in the output always means one was made here.
    Private-use and unassigned characters are left alone: they are inert.
    """
    out = []

    for char in text:
        if char == "\\":
            out.append("\\\\")

        elif char in _SHORT_ESCAPES:
            out.append(_SHORT_ESCAPES[char])

        elif unicodedata.category(char) in _ESCAPED_CATEGORIES:
            code = ord(char)

            if code < 0x100:
                out.append(f"\\x{code:02x}")

            elif code < 0x10000:
                out.append(f"\\u{code:04x}")

            else:
                out.append(f"\\U{code:08x}")

        else:
            out.append(char)

    return "".join(out)


_SHORT_ESCAPES = {"\n": "\\n", "\r": "\\r", "\t": "\\t"}

# Control, format (the bidi overrides, zero-width joiners) and surrogate.
_ESCAPED_CATEGORIES = {"Cc", "Cf", "Cs"}


def encodable(text: str, encoding: str | None) -> str:
    """``text`` with every character ``encoding`` cannot write escaped.

    The escapes are the ones the writer's ``backslashreplace`` would make
    (``\\xe9``, ``\\u65e5``), made before layout so that widths count the
    escaped text. None leaves ``text`` alone.
    """
    if encoding is None:
        return text

    return text.encode(encoding, "backslashreplace").decode(encoding)


def _char_width(char: str) -> int:
    if unicodedata.combining(char) or unicodedata.category(char) in ("Mn", "Me"):
        return 0

    if unicodedata.east_asian_width(char) in ("W", "F"):
        return 2

    return 1


def display_width(text: str) -> int:
    """The terminal columns ``text`` takes.

    Wide and full-width characters (CJK, most emoji) take two, combining
    marks none, and every other character one.
    """
    return sum(_char_width(char) for char in text)


def cut(text: str, width: int) -> tuple[str, str]:
    """``text`` split after the most characters that fit ``width`` columns.

    The head always takes at least one character, so a caller cutting in a
    loop always gets through ``text``; a wide character alone in a column
    narrower than it is the one case the head overruns ``width``.
    """
    used = 0

    for i, char in enumerate(text):
        used += _char_width(char)

        if used > width and i:
            return text[:i], text[i:]

    return text, ""


def quoted(text: str) -> str:
    """``text`` in double quotes, :func:`printable`, with ``"`` escaped."""
    return '"' + printable(text).replace('"', '\\"') + '"'


# --- counts and the summary line -------------------------------------------


class Counts(_Frozen):
    """How many resource changes per action, and how many output changes."""

    resources: dict[Action, int] = {}
    outputs: int = 0

    @classmethod
    def of(
        cls, changes: Iterable[Change], outputs: Iterable[OutputChange] = ()
    ) -> Counts:
        resources: dict[Action, int] = {}

        for change in changes:
            resources[change.action] = resources.get(change.action, 0) + 1

        return cls(resources=resources, outputs=sum(1 for _ in outputs))

    def __add__(self, other: Counts) -> Counts:
        resources = dict(self.resources)

        for action, n in other.resources.items():
            resources[action] = resources.get(action, 0) + n

        return Counts(resources=resources, outputs=self.outputs + other.outputs)

    @property
    def total(self) -> int:
        return sum(self.resources.values()) + self.outputs

    def tokens(self) -> list[tuple[Action | None, str]]:
        """Each non-zero count as ``(action, text)``; outputs carry None."""
        out: list[tuple[Action | None, str]] = []

        for action in ACTION_ORDER:
            n = self.resources.get(action, 0)

            if not n:
                continue

            symbol = COUNT_SYMBOLS.get(action)
            out.append((action, f"{symbol}{n}" if symbol else f"{action}={n}"))

        if self.outputs:
            out.append((None, f"outputs={self.outputs}"))

        return out

    def text(self) -> str:
        return " ".join(text for _, text in self.tokens())


def config_counts(config: ConfigPlan) -> Counts:
    return Counts.of(config.changes, config.outputs)


class Summary(_Frozen):
    """Which configs failed, changed and had no change, and the total counts.

    A failed config is always named, so a failure never reads as "no
    changes"; the failed segment is present even when it is zero.
    """

    failed: tuple[str, ...]
    changed: tuple[str, ...]
    clean: tuple[str, ...]
    counts: Counts

    def failed_text(self) -> str:
        return _named(len(self.failed), "failed", self.failed)

    def changed_text(self) -> str:
        text = f"{len(self.changed)} with changes"
        counts = self.counts.text()

        return f"{text} ({counts})" if counts else text

    def clean_text(self) -> str:
        return _named(len(self.clean), NO_CHANGE, self.clean)

    def parts(self) -> tuple[str, str, str]:
        """The failed, with-changes and no-change segments, in that order."""
        return (self.failed_text(), self.changed_text(), self.clean_text())

    def count_parts(self) -> tuple[str, str, str]:
        """:meth:`parts` as counts only, naming no config, for a summary
        beside a tree that already lists every config by name."""
        return (
            f"{len(self.failed)} failed",
            self.changed_text(),
            f"{len(self.clean)} with {NO_CHANGE}",
        )

    def line(self, parts: Sequence[str] | None = None) -> str:
        """The summary line; a renderer may pass :meth:`parts` restyled."""
        return SUMMARY_PREFIX + "; ".join(self.parts() if parts is None else parts)


def _named(n: int, word: str, names: Sequence[str]) -> str:
    if not names:
        return f"{n} {word}"

    return f"{n} {word} ({', '.join(printable(name) for name in names)})"


def summarize(configs: Sequence[ConfigPlan]) -> Summary:
    failed = tuple(c.name for c in configs if c.failed)
    clean = tuple(c.name for c in configs if c.clean)
    changing = [c for c in configs if not c.failed and not c.clean]

    counts = Counts()

    for config in changing:
        counts = counts + config_counts(config)

    return Summary(
        failed=failed,
        changed=tuple(c.name for c in changing),
        clean=clean,
        counts=counts,
    )


# --- entries: one labelled change ------------------------------------------


def change_flags(item: Change | OutputChange) -> tuple[str, ...]:
    """What distinguishes a change beyond its action, as short phrases.

    A replace always says its order (``-/+`` or ``+/-``); the rest appear
    only when they apply.
    """
    flags: list[str] = []

    if isinstance(item, Change):
        if item.action == Action.REPLACE:
            flags.append("+/-" if item.create_before_destroy else "-/+")

        if item.forget:
            flags.append("forgets old")

        if item.importing and item.action != Action.IMPORT:
            flags.append("importing")

        if item.previous_address:
            flags.append(f"from {item.previous_address}")

        if item.deposed:
            flags.append(f"deposed {item.deposed}")

    if item.action == Action.OTHER:
        flags.append("actions: " + ", ".join(item.actions))

    return tuple(printable(flag) for flag in flags)


class Entry(_Frozen):
    """One change as a renderer lists it.

    ``name`` is the resource's name and index (``disk[0]``), qualified by
    its type only where two entries in one node would otherwise share a
    name; an output is ``output.<name>``. ``changed`` names the attributes
    an update or replace changes, never their values.
    """

    name: str
    flags: tuple[str, ...]
    changed: tuple[str, ...]
    item: Change | OutputChange

    def label(self) -> str:
        """``name (flag, flag): attr, attr`` with the empty parts left out."""
        text = self.name

        if self.flags:
            text += f" ({', '.join(self.flags)})"

        if self.changed:
            text += f": {', '.join(self.changed)}"

        return text


def _index_text(index: str | int | None) -> str:
    if index is None:
        return ""

    # A masked key is bare; a plan key is always quoted (see _path_key).
    if isinstance(index, Masked | int):
        return f"[{index}]"

    return f"[{quoted(index)}]"


def _sort_key(value: str | int | None) -> tuple[int, Any]:
    if value is None:
        return (0, 0)

    if isinstance(value, int):
        return (1, value)

    return (2, value)


def _entries(
    changes: Sequence[Change], outputs: Sequence[OutputChange]
) -> tuple[Entry, ...]:
    ordered = sorted(
        changes,
        key=lambda c: (
            c.address.name,
            c.address.type,
            _sort_key(c.address.index),
            c.deposed or "",
        ),
    )

    names = [printable(c.address.name) + _index_text(c.address.index) for c in ordered]
    counts = Counter(names)

    entries = [
        Entry(
            name=f"{printable(c.address.type)}.{name}" if counts[name] > 1 else name,
            flags=change_flags(c),
            changed=tuple(printable(attr) for attr in c.changed),
            item=c,
        )
        for c, name in zip(ordered, names, strict=True)
    ]

    entries += [
        Entry(
            name=printable(OUTPUT_PREFIX + o.name),
            flags=change_flags(o),
            changed=(),
            item=o,
        )
        for o in sorted(outputs, key=lambda o: o.name)
    ]

    return tuple(entries)


# --- nesting by address ----------------------------------------------------


def _key_label(key: str | int) -> str:
    if isinstance(key, int):
        return f"[{key}]"

    # A masked key is bare, and the "(" in it keeps a plan key that spells
    # the same text quoted.
    if isinstance(key, Masked):
        return key

    if _BARE_KEY.fullmatch(key):
        return key

    return quoted(key)


def _segments(change: Change) -> tuple[str, ...]:
    """A module path as tree levels: each call's name, then its key if any."""
    segments: list[str] = []

    for name, key in change.address.module:
        segments.append(printable(name))

        if key is not None:
            segments.append(_key_label(key))

    return tuple(segments)


class PathNode(_Frozen):
    """One level of a module path, with the entries at that level.

    The root node has an empty ``label`` and holds the root module's
    resources and every output; each child is a module call's name, and a
    keyed call has its key (``harleydev.com``, ``[0]``) as a further child.
    """

    label: str
    entries: tuple[Entry, ...] = ()
    children: tuple[PathNode, ...] = ()


def _path_node(
    label: str,
    items: Sequence[tuple[tuple[str, ...], Change]],
    outputs: Sequence[OutputChange] = (),
) -> PathNode:
    here = [change for segments, change in items if not segments]

    below: dict[str, list[tuple[tuple[str, ...], Change]]] = {}

    for segments, change in items:
        if segments:
            below.setdefault(segments[0], []).append((segments[1:], change))

    children = tuple(
        _path_node(name, below[name]) for name in sorted(below, key=_child_order)
    )

    return PathNode(label=label, entries=_entries(here, outputs), children=children)


def _child_order(label: str) -> tuple[int, Any]:
    # ``[0]``-style count keys sort numerically, before named ones.
    if label.startswith("[") and label.endswith("]") and label[1:-1].isdigit():
        return (0, int(label[1:-1]))

    return (1, label)


def address_tree(
    changes: Sequence[Change], outputs: Sequence[OutputChange] = ()
) -> PathNode:
    """Nest ``changes`` by module address; ``outputs`` sit at the root."""
    return _path_node("", [(_segments(c), c) for c in changes], outputs)


# --- grouping --------------------------------------------------------------


class Bucket(_Frozen):
    """One config's changes for one action."""

    config: str
    action: Action
    changes: tuple[Change, ...]
    outputs: tuple[OutputChange, ...] = ()

    @property
    def counts(self) -> Counts:
        return Counts.of(self.changes, self.outputs)

    def tree(self) -> PathNode:
        return address_tree(self.changes, self.outputs)


class Group(_Frozen):
    """A top-level group: one config (``kind`` config) or one action.

    Under ``config`` grouping every config is a group, a failed or clean one
    with no buckets; under ``action`` grouping only actions that occur are,
    and failed and clean configs appear only in the :class:`Summary`.
    """

    kind: GroupBy
    label: str
    buckets: tuple[Bucket, ...] = ()
    failed: bool = False
    clean: bool = False

    @property
    def counts(self) -> Counts:
        counts = Counts()

        for bucket in self.buckets:
            counts = counts + bucket.counts

        return counts


def _buckets(config: ConfigPlan) -> Iterator[Bucket]:
    for action in ACTION_ORDER:
        changes = tuple(c for c in config.changes if c.action == action)
        outputs = tuple(o for o in config.outputs if o.action == action)

        if changes or outputs:
            yield Bucket(
                config=config.name, action=action, changes=changes, outputs=outputs
            )


def tree_order(configs: Sequence[ConfigPlan]) -> tuple[ConfigPlan, ...]:
    """``configs`` as a tree lists them: those with changes in the order
    given, then the failed and no-change ones together, by name."""
    settled = sorted(
        (c for c in configs if c.failed or c.clean),
        key=lambda c: (c.name.casefold(), c.name),
    )

    return (*(c for c in configs if not c.failed and not c.clean), *settled)


def group_configs(configs: Sequence[ConfigPlan], by: GroupBy) -> tuple[Group, ...]:
    """Group ``configs`` by config then action, or by action then config.

    Configs keep the order given; actions follow :data:`ACTION_ORDER`.
    """
    if by == "config":
        return tuple(
            Group(
                kind="config",
                label=config.name,
                buckets=tuple(_buckets(config)),
                failed=config.failed,
                clean=config.clean,
            )
            for config in configs
        )

    every = [bucket for config in configs for bucket in _buckets(config)]

    return tuple(
        Group(
            kind="action",
            label=action.value,
            buckets=tuple(b for b in every if b.action == action),
        )
        for action in ACTION_ORDER
        if any(b.action == action for b in every)
    )


# --- flat rows, for the table ----------------------------------------------


def _address_key(change: Change) -> tuple[Any, ...]:
    # By structure rather than by the address string, so ``disk[2]`` sorts
    # before ``disk[10]`` and a root resource before any module's.
    module = tuple((name, _sort_key(key)) for name, key in change.address.module)

    return (
        module,
        change.address.mode,
        change.address.type,
        change.address.name,
        _sort_key(change.address.index),
        change.deposed or "",
    )


class Row(_Frozen):
    """One line of a flat listing: a change, or a failed or clean config.

    Every text field is already :func:`printable`. ``type`` is empty for an
    output, and ``address`` is ``output.<name>``. A failed or clean config
    has ``status`` set and no ``action``; it carries nothing else.
    """

    config: str
    action: Action | None = None
    status: Literal["failed", "clean"] | None = None
    type: str = ""
    address: str = ""
    flags: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()
    item: Change | OutputChange | None = None


def _bucket_rows(bucket: Bucket) -> Iterator[Row]:
    config = printable(bucket.config)

    for change in sorted(bucket.changes, key=_address_key):
        yield Row(
            config=config,
            action=bucket.action,
            type=printable(change.address.type),
            address=printable(change.address.full),
            flags=change_flags(change),
            changed=tuple(printable(attr) for attr in change.changed),
            item=change,
        )

    for output in sorted(bucket.outputs, key=lambda o: o.name):
        yield Row(
            config=config,
            action=bucket.action,
            address=printable(OUTPUT_PREFIX + output.name),
            flags=change_flags(output),
            item=output,
        )


def table_rows(configs: Sequence[ConfigPlan], by: GroupBy) -> tuple[Row, ...]:
    """Every change as a :class:`Row`, in :func:`group_configs` order.

    Within one config and action, resources sort by address and outputs
    follow by name. Under ``config`` grouping a failed or clean config is a
    row of its own; under ``action`` grouping it is left to the summary.
    """
    rows: list[Row] = []

    for group in group_configs(configs, by):
        if group.failed or group.clean:
            rows.append(
                Row(
                    config=printable(group.label),
                    status="failed" if group.failed else "clean",
                )
            )

        for bucket in group.buckets:
            rows.extend(_bucket_rows(bucket))

    return tuple(rows)


# --- known values, for the detailed view -----------------------------------


def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _path_key(key: str) -> str:
    # A key the model masked is shown bare, so it never reads like a plan key
    # that spells the same text, which is always quoted.
    if isinstance(key, Masked):
        return f"[{key}]"

    if _IDENT.fullmatch(key):
        return f".{key}"

    return f"[{quoted(key)}]"


def _walk(path: str, value: Any, unknown: Any) -> Iterator[tuple[str, JsonValue]]:
    # Unknown until apply is True in after_unknown; under a mask the whole
    # subtree's unknowns are one bool, so a True there hides the subtree.
    if unknown is True or _is_empty(value):
        return

    if isinstance(value, dict):
        sub = unknown if isinstance(unknown, dict) else {}

        for key in sorted(value):
            yield from _walk(path + _path_key(key), value[key], sub.get(key))

    elif isinstance(value, list):
        sub = unknown if isinstance(unknown, list) else []

        for i, item in enumerate(value):
            yield from _walk(f"{path}[{i}]", item, sub[i] if i < len(sub) else None)

    else:
        yield path, value


def known_values(
    after: JsonValue, after_unknown: JsonValue
) -> list[tuple[str, JsonValue]]:
    """The known planned values as ``(path, scalar)`` pairs, sorted by path.

    Leaves out ``null``, ``""``, ``[]``, ``{}`` and anything unknown until
    apply, at any depth, and a map or list left with nothing to show. A
    top-level attribute's path is its name (``input``); deeper levels add
    ``.key``, ``["odd key"]`` or ``[0]``. A scalar value, as an output can
    be, has the empty path.
    """
    pairs = list(_walk("", after, after_unknown))

    return [(path.removeprefix("."), value) for path, value in pairs]


def value_text(value: JsonValue) -> str:
    """A scalar as the detailed view shows it.

    A masked value is bare ``(sensitive)``; every plan string is quoted, so
    a plan that holds the text ``(sensitive)`` shows ``"(sensitive)"``.
    """
    if isinstance(value, Masked):
        return value

    if isinstance(value, str):
        return quoted(value)

    return json.dumps(value)


# --- what was masked, for --explain-masking --------------------------------

MASKING_HEADING = "Masked:"


def _steps(path: Sequence[str | int]) -> str:
    return "".join(
        f"[{step}]" if isinstance(step, int) else _path_key(step) for step in path
    )


def _origin_text(origin: Origin) -> str:
    return f"{printable(origin.item)} {origin.side}{_steps(origin.path)}"


def masking_line(config: str, note: MaskNote) -> str:
    """One mask as ``config: item part path: rule[, collected from …]``.

    It names what was masked and where the matching secret was collected,
    never the secret, its length or a hash of it.
    """
    path = _steps(note.path).removeprefix(".")
    text = f"{printable(config)}: {printable(note.item)} {note.part}"

    if path:
        text += f" {path}"

    text += f": {note.rule}"

    if note.source is not None:
        text += f", collected from {_origin_text(note.source)}"

        if note.more:
            text += f" (and {note.more} more)"

    return text


def masking_lines(
    configs: Sequence[ConfigPlan],
    width: int | None = None,
    encoding: str | None = None,
) -> list[str]:
    """The ``--explain-masking`` section: a heading, then one entry a mask.

    With ``width`` set an entry breaks at spaces to fit, continuing four
    columns in; a word longer than the room stays whole, as an address
    does in the tree. Text ``encoding`` cannot write is escaped first, so
    the widths count the escapes.
    """
    lines = [masking_line(c.name, note) for c in configs for note in c.masking]
    out = [MASKING_HEADING]

    for line in lines or ["nothing"]:
        out.extend(_wrap_words("  ", encodable(line, encoding), "    ", width))

    return out


def _wrap_words(first: str, text: str, indent: str, width: int | None) -> list[str]:
    if width is None:
        return [first + text]

    head, *words = text.split(" ")
    lines: list[str] = []
    line = first + head

    for word in words:
        if display_width(f"{line} {word}") > width:
            lines.append(line)
            line = indent + word

        else:
            line = f"{line} {word}"

    lines.append(line)

    return lines
