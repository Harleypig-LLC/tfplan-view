"""The interactive interface: the tree view as a Textual app.

The tree nests by config, action, module path and entries (or action
first), the layout :mod:`tfplan_view.render_tree` printed before it drew
addresses as object paths, with keys to switch the grouping and the
detail and to expand and collapse it.

Textual is the optional ``tui`` extra, so nothing here imports it until
:func:`make_app` runs; without it that raises :class:`TextualMissing`.
:func:`outline` builds the tree as plain data first, so what is shown can
be checked with or without Textual installed.

Plan text never reaches Textual as a string: a string label is parsed as
markup, so a plan value ``[bold]`` would vanish or restyle the line.
Every label is assembled into a ``rich.text.Text`` from plain segments.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict

from tfplan_view.model import Action, ConfigPlan
from tfplan_view.summary import (
    Bucket,
    Counts,
    Entry,
    Group,
    GroupBy,
    PathNode,
    Summary,
    group_configs,
    known_values,
    printable,
    summarize,
    value_text,
)

INSTALL_HINT = "pip install 'tfplan-view[tui]'"

GAP = "  "

EMPTY_TEXT = "Nothing changes in any config; the summary names each one."

# The packages whose absence means the `tui` extra is not installed; Rich
# comes with Textual.
EXTRA_PACKAGES = frozenset({"textual", "rich"})

# A node's place in the tree: the plain labels from the top down to it.
Path = tuple[str, ...]

# Rich style names, the same colours the text tree uses.
ACTION_STYLES: dict[Action, str] = {
    Action.CREATE: "green",
    Action.UPDATE: "yellow",
    Action.REPLACE: "magenta",
    Action.DELETE: "red",
    Action.MOVE: "cyan",
    Action.IMPORT: "cyan",
    Action.FORGET: "blue",
    Action.OTHER: "white",
}

FAILED_STYLE = "bold red"

# One run of a label: its text, and a Rich style name or None for plain.
Segment = tuple[str, str | None]


class TextualMissing(RuntimeError):
    """Textual, the ``tui`` extra, is not installed."""

    def __init__(self) -> None:
        super().__init__(
            f"the interactive interface needs the `tui` extra: {INSTALL_HINT}"
        )


# --- the tree as plain data ------------------------------------------------


class Node(BaseModel):
    """One tree node: a label made of styled segments, and its children."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    label: tuple[Segment, ...]
    children: tuple[Node, ...] = ()

    @property
    def plain(self) -> str:
        return "".join(text for text, _ in self.label)


def _joined(*parts: Sequence[Segment]) -> tuple[Segment, ...]:
    """The non-empty ``parts`` as one label, separated by :data:`GAP`."""
    out: list[Segment] = []

    for part in parts:
        if not part:
            continue

        if out:
            out.append((GAP, None))

        out.extend(part)

    return tuple(out)


def _counts(counts: Counts) -> list[Segment]:
    out: list[Segment] = []

    for action, text in counts.tokens():
        if out:
            out.append((" ", None))

        out.append((text, ACTION_STYLES[action] if action else None))

    return out


def _action(action: Action) -> list[Segment]:
    return [(action.value, ACTION_STYLES[action])]


def outline(
    configs: Sequence[ConfigPlan], *, group: GroupBy, detailed: bool
) -> tuple[Node, ...]:
    """The top-level nodes for ``configs``, as the text tree nests them."""
    return tuple(_group_node(top, detailed) for top in group_configs(configs, group))


def _group_node(top: Group, detailed: bool) -> Node:
    if top.kind == "config":
        name = [(printable(top.label), "bold")]

        if top.failed:
            return Node(label=_joined(name, [("FAILED: did not plan", FAILED_STYLE)]))

        if top.clean:
            return Node(label=_joined(name, [("clean", "dim")]))

        return Node(
            label=_joined(name, _counts(top.counts)),
            children=tuple(
                _bucket_node(_joined(_action(b.action)), b, detailed)
                for b in top.buckets
            ),
        )

    return Node(
        label=_joined(_action(top.buckets[0].action), _counts(top.counts)),
        children=tuple(
            _bucket_node(
                _joined([(printable(b.config), "bold")], _counts(b.counts)),
                b,
                detailed,
            )
            for b in top.buckets
        ),
    )


def _bucket_node(label: tuple[Segment, ...], bucket: Bucket, detailed: bool) -> Node:
    return _path_node(label, bucket.tree(), detailed)


def _path_node(label: tuple[Segment, ...], node: PathNode, detailed: bool) -> Node:
    # Entries before deeper module levels, as the detailed text tree has it.
    entries = tuple(_entry_node(entry, detailed) for entry in node.entries)
    children = tuple(
        _path_node(((child.label, None),), child, detailed) for child in node.children
    )

    return Node(label=label, children=entries + children)


def _entry_node(entry: Entry, detailed: bool) -> Node:
    if not detailed:
        return Node(label=((entry.label(), None),))

    values = known_values(entry.item.after, entry.item.after_unknown)

    return Node(
        label=((entry.label(), None),),
        children=tuple(
            Node(
                label=(
                    ((f"{path} = ", "dim"), (value_text(value), None))
                    if path
                    else ((value_text(value), None),)
                )
            )
            for path, value in values
        ),
    )


def summary_segments(summary: Summary) -> tuple[Segment, ...]:
    """The summary line, its failed segment in red when anything failed."""
    failed, changed, clean = summary.parts()

    return (
        ("Summary: ", "bold"),
        (failed, FAILED_STYLE if summary.failed else None),
        ("; ", None),
        (changed, None),
        ("; ", None),
        (clean, None),
    )


def empty_text(summary: Summary) -> str:
    """What an empty tree says: that nothing changes, unless a config failed.

    Only action grouping can be empty with configs given, as failed and
    clean configs are not listed there, so a failure must not read as
    "nothing changes".
    """
    if not summary.failed:
        return EMPTY_TEXT

    names = ", ".join(printable(name) for name in summary.failed)

    return (
        f"No changes in the configs that planned; {len(summary.failed)} failed: {names}"
    )


def mode_text(group: GroupBy, detailed: bool) -> str:
    return f"Grouped by {group}, {'detailed' if detailed else 'compact'} view"


# --- the app ---------------------------------------------------------------


def make_app(configs: Sequence[ConfigPlan], *, group: GroupBy, detailed: bool) -> Any:
    """The Textual app for ``configs``; raises :class:`TextualMissing`."""
    try:
        from rich.text import Text
        from textual.app import App, ComposeResult
        from textual.binding import Binding, BindingType
        from textual.widgets import Footer, Static, Tree
        from textual.widgets.tree import TreeNode
    except ImportError as exc:
        # Only the extra being absent is ours to explain; a broken install
        # of it, or anything else, surfaces as it is.
        if exc.name in EXTRA_PACKAGES:
            raise TextualMissing from exc

        raise

    def text(segments: Sequence[Segment]) -> Text:
        # Text.assemble takes each string as plain text, never markup.
        return Text.assemble(*((t, s) if s else t for t, s in segments))

    # Defined here so the class, and Textual with it, exist only on demand.
    class PlanApp(App[int]):
        TITLE = "tfplan-view"

        CSS = """
        #plan { height: 1fr; }
        #status { height: auto; padding: 0 1; }
        """

        BINDINGS: ClassVar[list[BindingType]] = [
            Binding("g", "toggle_group", "Group"),
            Binding("d", "toggle_detail", "Detail"),
            Binding("e", "expand_all", "Expand all"),
            Binding("c", "collapse_all", "Collapse all"),
            Binding("q", "quit", "Quit"),
        ]

        def __init__(self) -> None:
            super().__init__()
            self.configs = tuple(configs)
            self.group: GroupBy = group
            self.detailed = detailed
            # Every branch's open state, kept across rebuilds so a toggle
            # does not reopen what was folded; unseen branches open.
            self.folds: dict[Path, bool] = {}

        def compose(self) -> ComposeResult:
            yield Tree[Path](Text("plans"), data=(), id="plan")
            yield Static(id="status")
            yield Footer()

        def on_mount(self) -> None:
            tree = self.query_one("#plan", Tree)
            tree.show_root = False
            self.rebuild()
            tree.focus()

        def rebuild(self) -> None:
            tree = self.query_one("#plan", Tree)
            self._remember(tree.root)
            cursor = tree.cursor_node.data if tree.cursor_node else None
            tree.clear()

            nodes = outline(self.configs, group=self.group, detailed=self.detailed)
            summary = summarize(self.configs)

            for node in nodes:
                self._add(tree.root, node, ())

            if not nodes:
                tree.root.add_leaf(Text(empty_text(summary), style="dim"), data=())

            tree.root.expand()

            if cursor:
                target = self._find(tree.root, cursor)

                # The cursor moves by line, and lines exist once drawn.
                if target is not None:
                    self.call_after_refresh(tree.move_cursor, target)

            status = text(summary_segments(summary))
            status.append("\n")
            status.append(mode_text(self.group, self.detailed), style="dim")
            self.query_one("#status", Static).update(status)

        def _remember(self, node: TreeNode[Path]) -> None:
            for child in node.children:
                if child.allow_expand and child.data:
                    self.folds[child.data] = child.is_expanded

                self._remember(child)

        def _find(self, node: TreeNode[Path], path: Path) -> TreeNode[Path] | None:
            for child in node.children:
                if child.data == path:
                    return child

                if child.data and path[: len(child.data)] == child.data:
                    return self._find(child, path)

            return None

        def _add(self, parent: TreeNode[Path], node: Node, above: Path) -> None:
            path = (*above, node.plain)

            if not node.children:
                parent.add_leaf(text(node.label), data=path)
                return

            branch = parent.add(
                text(node.label), data=path, expand=self.folds.get(path, True)
            )

            for child in node.children:
                self._add(branch, child, path)

        def action_toggle_group(self) -> None:
            self.group = "action" if self.group == "config" else "config"
            self.rebuild()

        def action_toggle_detail(self) -> None:
            self.detailed = not self.detailed
            self.rebuild()

        def action_expand_all(self) -> None:
            self.query_one("#plan", Tree).root.expand_all()

        def action_collapse_all(self) -> None:
            # The root is hidden, so it stays open and its children close.
            for child in self.query_one("#plan", Tree).root.children:
                child.collapse_all()

    return PlanApp()


def run_interactive(
    configs: Sequence[ConfigPlan], *, group: GroupBy, detailed: bool
) -> int:
    """Run the app until the user quits; raises :class:`TextualMissing`."""
    app = make_app(configs, group=group, detailed=detailed)
    app.run()

    return app.return_code or 0
