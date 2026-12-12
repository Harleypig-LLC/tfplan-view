"""The tree view's content: each address as a path into one object.

``module.hosts["a"].module.disk[0].linode_instance_disk.this`` is the path
``hosts`` → ``a`` → ``disk`` → element 0. ``module.`` keywords go, a
``for_each`` key is an object key, bare, and a ``count`` index is an array
element, drawn ``-``, or ``- <label>`` where the instance, like any list
element, has a string ``label`` of its own. The trailing ``type.name``
goes too when it is the only changed resource in its module instance;
otherwise it stays, by name, qualified by type only where two in the
instance share a name. A root resource keeps ``type.name``, and outputs
sit under an ``outputs`` node.

The compact view stops at the top-level module call, its key if it has
one, and one level more, rolling everything deeper into that node. The
detailed view hangs the values under each changed node: a create's
planned values, and an update's or replace's differences.

This module decides what is shown and leaves the drawing, the colour and
the glyphs to :mod:`tfplan_view.render_tree`. It reads the masked model
only, so nothing it returns can hold a secret the model did not mask.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from tfplan_view.model import (
    Action,
    Change,
    Masked,
    OutputChange,
    pair_elements,
)
from tfplan_view.summary import ACTION_ORDER, printable, quoted

UNKNOWN = "(known after apply)"
ARROW = " → "
ASCII_ARROW = " -> "
TIMES = "\u00d7"  # U+00D7 MULTIPLICATION SIGN
ELEMENT = "-"
OUTPUTS = "outputs"

_Kind = Literal["name", "key", "index", "outputs"]
# Outputs come after every resource, as they do in a plan.
_KIND_ORDER = {"name": 0, "key": 1, "index": 2, "outputs": 3}

# One step of a path: a name (a module call, a resource), a for_each key,
# or a count index.
_Step = tuple[_Kind, str | int]


@dataclass(frozen=True)
class Tag:
    """What a change node says in parentheses: its action, unless the
    grouping already says it, its flags, and how many changes it holds."""

    action: Action | None
    flags: tuple[str, ...] = ()
    count: int = 1


@dataclass
class Node:
    """One line of the tree.

    ``tags`` describe the changes at or rolled up into a path node;
    ``note`` the parts a value line adds (``added``, ``forces
    replacement``). Every text is already :func:`printable`.
    """

    label: str
    tags: tuple[Tag, ...] = ()
    note: tuple[str, ...] = ()
    children: list[Node] = field(default_factory=list)


# --- address to path -------------------------------------------------------


def crowded_instances(changes: Iterable[Change]) -> set[tuple[Any, ...]]:
    """The module instances holding more than one changed resource.

    The instances of one ``count`` or ``for_each`` resource are one resource.
    """
    resources = {(c.address.module, c.address.type, c.address.name) for c in changes}
    counts = Counter(module for module, _, _ in resources)

    return {module for module, n in counts.items() if n > 1}


def _key_step(key: str | int) -> _Step:
    return ("index", key) if isinstance(key, int) else ("key", key)


def resource_path(
    change: Change, crowded: set[tuple[Any, ...]], names: Counter[Any]
) -> tuple[_Step, ...]:
    """``change``'s address as path steps; ``names`` counts the shown
    resource names per module instance, to qualify a shared one."""
    address = change.address
    steps: list[_Step] = []

    for name, key in address.module:
        steps.append(("name", name))

        if key is not None:
            steps.append(_key_step(key))

    if not address.module:
        steps.append(("name", f"{address.type}.{address.name}"))

    elif address.module in crowded:
        shared = names[(address.module, address.name)] > 1
        name = f"{address.type}.{address.name}" if shared else address.name
        steps.append(("name", name))

    # Where the resource's own step is gone, its index is the instance's.
    if address.index is not None:
        steps.append(_key_step(address.index))

    return tuple(steps)


def compact_depth(change: Change) -> int:
    """How many steps of ``change``'s path the compact view shows."""
    module = change.address.module

    if not module:
        return 1

    return 3 if module[0][1] is not None else 2


def _step_label(step: _Step) -> str:
    kind, value = step

    if kind == "index":
        return ELEMENT

    if kind == "outputs":
        return OUTPUTS

    if kind == "key" and isinstance(value, str):
        return instance_key_text(value)

    return printable(str(value))


def instance_key_text(key: str) -> str:
    """A ``for_each`` key: bare, unless it would read as something else.

    A plan key is quoted only where bare it would pass for the element
    marker, a mask, or nothing at all; a masked key is always bare, as its
    own marker.
    """
    if isinstance(key, Masked):
        return str(key)

    return quoted(key) if key == "" else _bare_text(key)


def _bare_text(text: str) -> str:
    """Plan text bare, or quoted where bare it would read as the tree's own
    text: the element marker, a mask, the unknown marker, or text whose
    leading or trailing whitespace would not show."""
    if (
        text in (ELEMENT, UNKNOWN)
        or text.startswith("<masked")
        or text[:1].isspace()
        or text[-1:].isspace()
    ):
        return quoted(text)

    return printable(text)


LABEL = "label"


def label_text(value: Any) -> str | None:
    """How an element names itself: its top-level string ``label``.

    None where there is none to show: ``value`` is not an object, or its
    label is missing, empty or not a string. A masked label is its marker.
    """
    if not isinstance(value, dict):
        return None

    label = value.get(LABEL)

    if isinstance(label, Masked):
        return str(label)

    if not isinstance(label, str) or not label:
        return None

    return _bare_text(label)


def element_text(label: str | None) -> str:
    return ELEMENT if label is None else f"{ELEMENT} {label}"


def _without_label(value: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in value.items() if k != LABEL}


def _changed_label(
    before: Any, after: Any, arrow: str, unchanged: bool
) -> tuple[str, bool] | None:
    """An element's label across an update and whether it changed, or None
    where either side has none, which leaves its ``label`` line to say what
    happened.

    ``unchanged`` says the model found a label masked on both sides equal.
    """
    old, new = label_text(before), label_text(after)

    if old is None or new is None:
        return None

    if before[LABEL] == after[LABEL] or unchanged:
        return new, False

    return old + arrow + new, True


def _step_order(step: _Step) -> tuple[int, Any]:
    kind, value = step

    return (_KIND_ORDER[kind], value if kind == "index" else str(value))


# --- tags ------------------------------------------------------------------


def change_tag(item: Change | OutputChange, with_action: bool) -> Tag:
    """``item``'s action, unless ``with_action`` is false, and its flags."""
    flags: list[str] = []

    if isinstance(item, Change):
        if item.action == Action.REPLACE and item.create_before_destroy:
            flags.append("new one first")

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

    return Tag(
        action=item.action if with_action else None,
        flags=tuple(printable(flag) for flag in flags),
    )


def rolled_up(
    items: Sequence[Change | OutputChange], with_action: bool
) -> tuple[Tag, ...]:
    """One tag per distinct action and flags, with its count, in action order."""
    counts = Counter(change_tag(item, with_action) for item in items)

    def order(tag: Tag) -> tuple[int, tuple[str, ...]]:
        action = tag.action

        return (ACTION_ORDER.index(action) if action else -1, tag.flags)

    return tuple(
        Tag(action=tag.action, flags=tag.flags, count=counts[tag])
        for tag in sorted(counts, key=order)
    )


# A run of a node's parenthesised part: its text, and the action it names,
# for a renderer to colour, or None.
Run = tuple[str, Action | None]


def tag_runs(tags: Sequence[Tag], times: str = TIMES) -> list[Run]:
    """``tags`` as their parenthesised part, ``(create, new one first x2)``,
    or nothing when no tag says anything; ``times`` marks a count."""
    texts: list[list[Run]] = []

    for tag in tags:
        runs: list[Run] = [(tag.action.value, tag.action)] if tag.action else []

        for flag in tag.flags:
            runs += [(", ", None)] if runs else []
            runs.append((flag, None))

        if tag.count > 1:
            runs.append(
                (f" {times}{tag.count}" if runs else f"{times}{tag.count}", None)
            )

        if runs:
            texts.append(runs)

    if not texts:
        return []

    # A tag's own flags are comma-separated, so tags are told apart by
    # semicolons whenever one carries any.
    sep = "; " if any(tag.flags for tag in tags) else ", "
    out: list[Run] = [("(", None)]

    for i, runs in enumerate(texts):
        out += [(sep, None)] if i else []
        out += runs

    out.append((")", None))

    return out


def note_text(note: Sequence[str]) -> str:
    """A value line's notes, ``(added, forces replacement)``, or nothing."""
    return f"({', '.join(note)})" if note else ""


# --- values ----------------------------------------------------------------


def value_text(value: Any) -> str:
    """A scalar: a mask bare, as its own marker; a plan string bare unless
    it would read as the tree's own text (:func:`_bare_text`)."""
    if isinstance(value, Masked):
        return str(value)

    if isinstance(value, str):
        return _bare_text(value)

    return json.dumps(value)


def key_text(key: str) -> str:
    """A map key, by the same rule as an instance key."""
    return instance_key_text(key)


def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _is_container(value: Any) -> bool:
    return isinstance(value, dict | list)


def _line(key: str | None, text: str, note: tuple[str, ...] = ()) -> Node:
    return Node(label=text if key is None else f"{key} = {text}", note=note)


def value_nodes(
    key: str | None, value: Any, unknown: Any = None, show_unknown: bool = False
) -> Node | None:
    """``value`` as a node, or None when nothing in it is shown.

    Leaves out ``null``, ``""``, ``[]``, ``{}`` and a container empty once
    they are gone; a value unknown until apply is left out too, unless
    ``show_unknown``. ``key`` is None for a list element.
    """
    if unknown is True:
        return _line(key, UNKNOWN) if show_unknown else None

    # A masked value is one line, whatever shape it had.
    if isinstance(value, Masked):
        return _line(key, str(value))

    label = label_text(value) if key is None else None

    if label is not None:
        # The element names itself, so its own label line is not repeated.
        children = _map_nodes(_without_label(value), unknown, show_unknown)

        return Node(label=element_text(label), children=children)

    if isinstance(value, dict) or (value is None and isinstance(unknown, dict)):
        children = _map_nodes(value or {}, unknown, show_unknown)

    elif isinstance(value, list) or (value is None and isinstance(unknown, list)):
        children = _list_nodes(value or [], unknown, show_unknown)

    elif _is_empty(value):
        return None

    else:
        return _line(key, value_text(value))

    if not children:
        return None

    return Node(label=ELEMENT if key is None else key, children=children)


def _map_nodes(value: dict[str, Any], unknown: Any, show_unknown: bool) -> list[Node]:
    unknowns = unknown if isinstance(unknown, dict) else {}
    keys = value.keys() | (unknowns.keys() if show_unknown else set())
    out = []

    for k in sorted(keys):
        node = value_nodes(key_text(k), value.get(k), unknowns.get(k), show_unknown)

        if node is not None:
            out.append(node)

    return out


def _list_nodes(value: list[Any], unknown: Any, show_unknown: bool) -> list[Node]:
    unknowns = unknown if isinstance(unknown, list) else []
    out = []

    for i in range(max(len(value), len(unknowns) if show_unknown else 0)):
        node = value_nodes(
            None,
            value[i] if i < len(value) else None,
            unknowns[i] if i < len(unknowns) else None,
            show_unknown,
        )

        if node is not None:
            out.append(node)

    return out


def planned_nodes(after: Any, after_unknown: Any, named: bool = False) -> list[Node]:
    """A create's planned values, one node per attribute shown; ``named``
    leaves out the ``label`` its node already shows."""
    if isinstance(after, dict):
        values = _without_label(after) if named else after

        return _map_nodes(values, after_unknown, show_unknown=False)

    node = value_nodes(None, after, after_unknown)

    return [] if node is None else [node]


# --- differences -----------------------------------------------------------


def _same_unmasked(old: Any, new: Any) -> bool:
    """Whether two masked values read the same with every marker taken as
    the same marker: the prior side's ``<masked old data>`` and the planned
    side's ``<masked new data>`` hide what the model compared. Leaves
    compare by type as well, as the model's JSON comparison does, so
    ``true`` is not ``1`` and ``1`` is not ``1.0``."""
    if isinstance(old, Masked) or isinstance(new, Masked):
        return isinstance(old, Masked) and isinstance(new, Masked)

    if isinstance(old, dict) and isinstance(new, dict):
        return old.keys() == new.keys() and all(
            _same_unmasked(old[k], new[k]) for k in old
        )

    if isinstance(old, list) and isinstance(new, list):
        return len(old) == len(new) and all(
            _same_unmasked(a, b) for a, b in zip(old, new, strict=True)
        )

    return type(old) is type(new) and old == new


class _Diff:
    """The differences between a masked ``before`` and ``after``."""

    def __init__(
        self,
        forced: Iterable[tuple[str | int, ...]],
        arrow: str,
        unchanged: Iterable[tuple[str | int, ...]] = (),
    ) -> None:
        self.forced = set(forced)
        self.arrow = arrow
        # In the diff's coordinates: after's index for a paired element.
        self.unchanged = set(unchanged)

    def _tag(self, path: tuple[str | int, ...], *note: str) -> tuple[str, ...]:
        if path in self.forced:
            return (*note, "forces replacement")

        return note

    def nodes(
        self,
        key: str | None,
        before: Any,
        after: Any,
        unknown: Any,
        path: tuple[str | int, ...],
    ) -> list[Node]:
        # Masked on both sides over equal real values: unchanged.
        if (
            path in self.unchanged
            and isinstance(before, Masked)
            and isinstance(after, Masked)
        ):
            return []

        if unknown is True:
            return self._becomes_unknown(key, before, path)

        if after is None and isinstance(unknown, dict | list):
            after = {} if isinstance(unknown, dict) else []

        if isinstance(before, dict) and isinstance(after, dict):
            return self._map(key, before, after, unknown, path)

        if isinstance(before, list) and isinstance(after, list):
            return self._list(key, before, after, unknown, path)

        return self._replaced(key, before, after, unknown, path)

    def _becomes_unknown(
        self, key: str | None, before: Any, path: tuple[str | int, ...]
    ) -> list[Node]:
        old = value_nodes(key, before)

        # Only a known value becoming unknown is a difference to show; a
        # value no plan side knows yet says nothing.
        if old is None:
            return []

        if old.children:
            return [_line(key, UNKNOWN, self._tag(path, "was set"))]

        old_text = old.label if key is None else old.label[len(key) + 3 :]

        return [_line(key, old_text + self.arrow + UNKNOWN, self._tag(path))]

    def _map(
        self,
        key: str | None,
        before: dict[str, Any],
        after: dict[str, Any],
        unknown: Any,
        path: tuple[str | int, ...],
    ) -> list[Node]:
        unknowns = unknown if isinstance(unknown, dict) else {}
        label, relabelled = None, False

        if key is None:
            masked_equal = (*path, LABEL) in self.unchanged
            named = _changed_label(before, after, self.arrow, masked_equal)

            if named is not None:
                label, relabelled = named

        children: list[Node] = []

        for k in sorted(before.keys() | after.keys() | unknowns.keys()):
            if label is not None and k == LABEL:
                continue

            children += self.nodes(
                key_text(k), before.get(k), after.get(k), unknowns.get(k), (*path, k)
            )

        if not children and not relabelled:
            return []

        text = element_text(label) if key is None else key

        return [Node(text, note=self._tag(path), children=children)]

    def _list(
        self,
        key: str | None,
        before: list[Any],
        after: list[Any],
        unknown: Any,
        path: tuple[str | int, ...],
    ) -> list[Node]:
        unknowns = unknown if isinstance(unknown, list) else []

        def u(i: int) -> Any:
            return unknowns[i] if i < len(unknowns) else None

        pairing, pairs = pair_elements(before, after)
        children: list[Node] = []

        if pairing is None:
            kept_before, kept_after = self._kept(before, after, path)

            # Equal elements pair one for one, so a dropped or added copy
            # of a duplicate shows.
            for i, old in enumerate(before):
                if i in kept_before:
                    continue

                for j, new in enumerate(after):
                    if j not in kept_after and old == new:
                        kept_before.add(i)
                        kept_after.add(j)
                        break

            for i, item in enumerate(before):
                if i not in kept_before:
                    children += self._whole(item, None, "removed", (*path, i))

            for i, item in enumerate(after):
                if u(i) is True or i not in kept_after:
                    children += self._whole(item, u(i), "added", (*path, i))

        else:
            for i, item in enumerate(before):
                j = pairs.get(i)

                if j is None:
                    children += self._whole(item, None, "removed", (*path, i))
                    continue

                new = after[j]
                changed = self._map(None, item, new, u(j), (*path, j))
                name = item[pairing]

                # Paired by index, its key changed: the map's own line says so.
                if changed and pairing != LABEL and name == new[pairing]:
                    first = _line(key_text(pairing), value_text(name), ("changed",))
                    changed[0].children.insert(0, first)

                children += changed

            paired = set(pairs.values())

            for j, new in enumerate(after):
                if j not in paired:
                    children += self._whole(new, u(j), "added", (*path, j))

        if not children:
            return []

        return [
            Node(
                ELEMENT if key is None else key, note=self._tag(path), children=children
            )
        ]

    def _kept(
        self, before: list[Any], after: list[Any], path: tuple[str | int, ...]
    ) -> tuple[set[int], set[int]]:
        """The elements of an unkeyed list left out as unchanged under masks.

        The model notes each after element it found equal in real value to
        a before element of its own. Each is kept with the first unkept
        before element that reads the same once masks are set aside, one
        for one; one with no such element still shows.
        """
        kept_before: set[int] = set()
        kept_after: set[int] = set()

        for j, new in enumerate(after):
            if (*path, j) not in self.unchanged:
                continue

            for i, old in enumerate(before):
                if i not in kept_before and _same_unmasked(old, new):
                    kept_before.add(i)
                    kept_after.add(j)
                    break

        return kept_before, kept_after

    def _whole(
        self, item: Any, unknown: Any, how: str, path: tuple[str | int, ...]
    ) -> list[Node]:
        node = value_nodes(None, item, unknown, show_unknown=how == "added")

        if node is None:
            return []

        node.note = self._tag(path, how)

        return [node]

    def _replaced(
        self,
        key: str | None,
        before: Any,
        after: Any,
        unknown: Any,
        path: tuple[str | int, ...],
    ) -> list[Node]:
        if before == after:
            return []

        old = value_nodes(key, before)
        new = value_nodes(key, after, unknown, show_unknown=True)

        if old is None and new is None:
            return []

        if old is None and new is not None:
            new.note = self._tag(path, "added")

            return [new]

        if new is None and old is not None:
            old.note = self._tag(path, "removed")

            return [old]

        assert old is not None and new is not None

        if not old.children and not new.children:
            old_text = old.label if key is None else old.label[len(key) + 3 :]
            new_text = new.label if key is None else new.label[len(key) + 3 :]

            return [_line(key, old_text + self.arrow + new_text, self._tag(path))]

        # A container became a scalar, or the other way: show both whole.
        old.note = self._tag(path, "removed")
        new.note = self._tag(path, "added")

        return [old, new]


def difference_nodes(
    before: Any,
    after: Any,
    unknown: Any,
    forced: Iterable[tuple[str | int, ...]] = (),
    arrow: str = ARROW,
    unchanged: Iterable[tuple[str | int, ...]] = (),
    named: bool = False,
) -> list[Node]:
    """An update's or replace's differences, one node per attribute.

    A value masked on both sides shows its old marker going to its new
    one, unless its path is in ``unchanged``: the model compared the two
    real values and found them equal. ``named`` leaves out the ``label``
    the node above already shows.
    """
    diff = _Diff(forced, arrow, unchanged)

    if not isinstance(before, dict) or not isinstance(after, dict):
        return diff.nodes(None, before, after, unknown, ())

    unknowns = unknown if isinstance(unknown, dict) else {}
    out: list[Node] = []

    for k in sorted(before.keys() | after.keys() | unknowns.keys()):
        if named and k == LABEL:
            continue

        out += diff.nodes(
            key_text(k), before.get(k), after.get(k), unknowns.get(k), (k,)
        )

    out.sort(key=lambda node: node.label)

    return out


def _detail(item: Change | OutputChange, arrow: str, named: bool = False) -> list[Node]:
    if item.action in (Action.UPDATE, Action.REPLACE):
        forced = item.replace_paths if isinstance(item, Change) else ()

        return difference_nodes(
            item.before,
            item.after,
            item.after_unknown,
            forced,
            arrow,
            item.unchanged,
            named,
        )

    if item.action in (Action.DELETE, Action.FORGET):
        return []

    return planned_nodes(item.after, item.after_unknown, named)


def _instance_label(item: Change, arrow: str) -> str | None:
    """The label a ``count`` instance names itself by, as for a list
    element: across an update where both sides have one, else the side
    the change shows."""
    if item.action in (Action.UPDATE, Action.REPLACE):
        named = _changed_label(
            item.before, item.after, arrow, (LABEL,) in item.unchanged
        )

        return None if named is None else named[0]

    if item.action in (Action.DELETE, Action.FORGET):
        return label_text(item.before)

    return label_text(item.after)


# --- the tree --------------------------------------------------------------


@dataclass
class _Trie:
    items: list[Change | OutputChange] = field(default_factory=list)
    below: dict[_Step, _Trie] = field(default_factory=dict)
    # A change sits here at a count index, not rolled up from below.
    own_index: bool = False

    def at(self, path: Sequence[_Step]) -> _Trie:
        node = self

        for step in path:
            node = node.below.setdefault(step, _Trie())

        return node


@dataclass(frozen=True)
class _View:
    detailed: bool
    with_action: bool
    arrow: str


def object_tree(
    changes: Sequence[Change],
    outputs: Sequence[OutputChange] = (),
    *,
    crowded: set[tuple[Any, ...]] | None = None,
    detailed: bool,
    with_action: bool = True,
    arrow: str = ARROW,
) -> list[Node]:
    """The top-level nodes for ``changes`` and ``outputs``.

    ``crowded`` names the module instances with more than one changed
    resource (:func:`crowded_instances`); it defaults to those among
    ``changes``, and a caller showing part of a config passes the whole
    config's. ``with_action`` false leaves the action out of every tag,
    for a grouping that already names it. ``arrow`` joins an old value to
    its new one.
    """
    if crowded is None:
        crowded = crowded_instances(changes)

    names: Counter[Any] = Counter()
    seen: set[tuple[Any, ...]] = set()

    for change in changes:
        address = change.address
        ident = (address.module, address.type, address.name)

        if ident not in seen:
            seen.add(ident)
            names[(address.module, address.name)] += 1

    root = _Trie()

    for change in changes:
        full = resource_path(change, crowded, names)
        path = full if detailed else full[: compact_depth(change)]
        here = root.at(path)
        here.items.append(change)

        # The node is the resource itself when its path ends at an index,
        # its own or, where its own step is gone, its module instance's.
        if path == full and full[-1][0] == "index":
            here.own_index = True

    for output in outputs:
        root.at((("outputs", OUTPUTS), ("name", output.name))).items.append(output)

    return _children(root, _View(detailed, with_action, arrow))


def _children(trie: _Trie, view: _View) -> list[Node]:
    return [
        _node(_step_label(step), trie.below[step], view)
        for step in sorted(trie.below, key=_step_order)
    ]


def _node(label: str, trie: _Trie, view: _View) -> Node:
    below = _children(trie, view)
    named = False

    if trie.own_index and len(trie.items) == 1:
        [item] = trie.items

        if isinstance(item, Change):
            text = _instance_label(item, view.arrow)
            named = text is not None
            label = element_text(text)

    if not view.detailed:
        # Everything below the compact depth was put at it, so a node's own
        # items are what it rolls up.
        tags = rolled_up(trie.items, view.with_action)

        return Node(label=label, tags=tags, children=below)

    if not trie.items:
        return Node(label=label, children=below)

    if len(trie.items) == 1:
        [item] = trie.items

        return _item_node(label, item, view, below, named)

    # Two changes at one path (a deposed object beside the current one):
    # each is a node of its own, named by its tag.
    nodes = [_item_node("", item, view, []) for item in trie.items]

    return Node(label=label, children=nodes + below)


def _item_node(
    label: str,
    item: Change | OutputChange,
    view: _View,
    below: list[Node],
    named: bool = False,
) -> Node:
    tag = change_tag(item, view.with_action)
    detail = _detail(item, view.arrow, named)

    # An output whose value is one line shows it on its own line.
    if (
        isinstance(item, OutputChange)
        and not _is_container(item.after)
        and not _is_container(item.before)
        and len(detail) == 1
        and not detail[0].children
        and not detail[0].note
    ):
        return Node(label=f"{label} = {detail[0].label}", tags=(tag,), children=below)

    tags = (tag,) if tag.action or tag.flags else ()

    return Node(label=label, tags=tags, children=detail + below)
