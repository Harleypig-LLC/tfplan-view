"""The interactive interface: the printed tree as a Textual app.

What each node says is :mod:`tfplan_view.object_tree`'s, as it is for the
printed tree with ``--detailed``: the interface always shows the values.
Configs are listed in :func:`~tfplan_view.summary.tree_order`, and the
app opens with every branch folded, one line per config (or per action).

Each grouping's tree is built once, on first use, and kept: switching the
grouping shows the other tree rather than rebuilding either. A branch's
children are added to the widget only when it is first opened, so the
cost of opening the app does not grow with the plan.

Textual is the optional ``tui`` extra, so nothing here imports it until
:func:`make_app` runs; without it that raises :class:`TextualMissing`.
:func:`outline` builds the tree as plain data first, so what is shown can
be checked with or without Textual installed.

Plan text never reaches Textual as a string: a string label is parsed as
markup, so a plan value ``[bold]`` would vanish or restyle the line.
Every label is assembled into a ``rich.text.Text`` from plain segments.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict

from tfplan_view import object_tree as ot
from tfplan_view.model import Action, Change, ConfigPlan, OutputChange
from tfplan_view.summary import (
    NO_CHANGE,
    OUTPUT_CHANGES_ONLY,
    SUMMARY_PREFIX,
    Bucket,
    Counts,
    Group,
    GroupBy,
    Summary,
    group_configs,
    printable,
    summarize,
    tree_order,
)

INSTALL_HINT = "pip install 'tfplan-view[tui]'"

GAP = "  "

EMPTY_TEXT = "Nothing changes in any config; the summary counts them."

# The packages whose absence means the `tui` extra is not installed; Rich
# comes with Textual.
EXTRA_PACKAGES = frozenset({"textual", "rich"})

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

# The expand marker before a branch's label; a node that cannot open gets
# a blank as wide, so a branch and a leaf at one depth share a column.
OPEN_MARK = "- "
CLOSED_MARK = "+ "
NO_MARK = " " * len(CLOSED_MARK)

# One run of a label: its text, and a Rich style name or None for plain.
Segment = tuple[str, str | None]

Crowded = dict[str, set[tuple[Any, ...]]]


class TextualMissing(RuntimeError):
    """Textual, the ``tui`` extra, is not installed."""

    def __init__(self) -> None:
        super().__init__(
            f"the interactive interface needs the `tui` extra: {INSTALL_HINT}"
        )


# --- the tree as plain data ------------------------------------------------


class Node(BaseModel):
    """One tree node: a label made of styled segments, and its children.

    ``outputs`` marks an ``output changes`` branch, shown only while
    output changes are (``--outputs``, or the ``o`` key), its label dimmed.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    label: tuple[Segment, ...]
    children: tuple[Node, ...] = ()
    outputs: bool = False
    # The label while output changes are hidden, where it differs.
    hidden_label: tuple[Segment, ...] | None = None

    @property
    def plain(self) -> str:
        return "".join(text for text, _ in self.label)

    def label_for(self, outputs: bool) -> tuple[Segment, ...]:
        """The label with output changes shown, or hidden."""
        if outputs or self.hidden_label is None:
            return self.label

        return self.hidden_label

    def shown(self, outputs: bool) -> tuple[Node, ...]:
        """The children shown, with or without the ``output changes``
        branch."""
        return tuple(c for c in self.children if outputs or not c.outputs)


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


def _counts(counts: Counts, outputs: bool = True) -> list[Segment]:
    out: list[Segment] = []

    for action, text in counts.tokens(outputs):
        if out:
            out.append((" ", None))

        out.append((text, ACTION_STYLES[action] if action else None))

    return out


def _labels(
    head: Sequence[Segment], counts: Counts
) -> tuple[tuple[Segment, ...], tuple[Segment, ...] | None]:
    """A counted line's label with output changes shown, and the one with
    them hidden where it differs."""
    label = _joined(head, _counts(counts))

    if not counts.outputs:
        return label, None

    rest = _counts(counts, outputs=False) or [(OUTPUT_CHANGES_ONLY, "dim")]

    return label, _joined(head, rest)


def _from_tree(node: ot.Node, outputs: bool = False) -> Node:
    """An :mod:`~tfplan_view.object_tree` node, labelled as the printed
    tree labels it: its text, then its tags and notes in parentheses."""
    tags = [(t, ACTION_STYLES[a] if a else None) for t, a in ot.tag_runs(node.tags)]
    note = ot.note_text(node.note)
    label = [(node.label, "dim" if outputs else None)] if node.label else []

    return Node(
        label=_joined(label, tags, [(note, None)] if note else []),
        children=tuple(_from_tree(child) for child in node.children),
        outputs=outputs,
    )


def _content(
    changes: Sequence[Change],
    outputs: Sequence[OutputChange],
    crowded: set[tuple[Any, ...]],
    with_action: bool,
) -> tuple[Node, ...]:
    # The outputs are built apart so their branch is known without reading
    # labels: a module call may itself be named "outputs".
    resources = ot.object_tree(
        changes, crowded=crowded, detailed=True, with_action=with_action
    )
    branch = ot.object_tree(
        (), outputs, crowded=crowded, detailed=True, with_action=with_action
    )

    return (
        *(_from_tree(n) for n in resources),
        *(_from_tree(n, outputs=True) for n in branch),
    )


def outline(configs: Sequence[ConfigPlan], *, group: GroupBy) -> tuple[Node, ...]:
    """The top-level nodes for ``configs``, as the printed tree nests them
    with ``--detailed --outputs``; :meth:`Node.shown` leaves the outputs
    out."""
    crowded = {c.name: ot.crowded_instances(c.changes) for c in configs}

    return tuple(
        _group_node(top, crowded) for top in group_configs(tree_order(configs), group)
    )


def _group_node(top: Group, crowded: Crowded) -> Node:
    if top.kind == "config":
        name = [(printable(top.label), "bold")]

        if top.failed:
            return Node(label=_joined(name, [("FAILED: did not plan", FAILED_STYLE)]))

        if top.clean:
            return Node(label=_joined(name, [(NO_CHANGE, "dim")]))

        changes = tuple(c for b in top.buckets for c in b.changes)
        outputs = tuple(o for b in top.buckets for o in b.outputs)

        label, hidden = _labels(name, top.counts)

        return Node(
            label=label,
            hidden_label=hidden,
            children=_content(changes, outputs, crowded[top.label], True),
        )

    action = top.buckets[0].action
    label, hidden = _labels([(action.value, ACTION_STYLES[action])], top.counts)

    return Node(
        label=label,
        hidden_label=hidden,
        children=tuple(_bucket_node(b, crowded) for b in top.buckets),
    )


def _bucket_node(bucket: Bucket, crowded: Crowded) -> Node:
    label, hidden = _labels([(printable(bucket.config), "bold")], bucket.counts)

    return Node(
        label=label,
        hidden_label=hidden,
        children=_content(
            bucket.changes, bucket.outputs, crowded[bucket.config], False
        ),
    )


def walk(nodes: Sequence[Node], outputs: bool) -> Iterator[Node]:
    """Every node shown under ``nodes``, depth first."""
    for node in nodes:
        yield node
        yield from walk(node.shown(outputs), outputs)


def summary_segments(summary: Summary) -> tuple[Segment, ...]:
    """The summary as counts only, naming no config, the failed count red
    when anything failed: the tree above already lists every config."""
    failed, changed, clean = summary.count_parts()

    return (
        (SUMMARY_PREFIX, "bold"),
        (failed, FAILED_STYLE if summary.failed else None),
        ("; ", None),
        (changed, None),
        ("; ", None),
        (clean, None),
    )


def empty_text(summary: Summary) -> str:
    """What an empty tree says: that nothing changes, unless a config failed.

    Only action grouping can be empty with configs given, as failed and
    no-change configs are not listed there, so a failure must not read as
    "nothing changes".
    """
    if not summary.failed:
        return EMPTY_TEXT

    names = ", ".join(printable(name) for name in summary.failed)

    return (
        f"No changes in the configs that planned; {len(summary.failed)} failed: {names}"
    )


def group_text(group: GroupBy) -> str:
    """The ``g`` key's description, naming the grouping showing."""
    return f"Group: {group}"


def outputs_text(shown: bool) -> str:
    """The ``o`` key's description, naming what pressing it does."""
    return "Hide Outputs" if shown else "Show Outputs"


# --- the app ---------------------------------------------------------------


def make_app(
    configs: Sequence[ConfigPlan], *, group: GroupBy, outputs: bool = False
) -> Any:
    """The Textual app for ``configs``; raises :class:`TextualMissing`."""
    try:
        from rich.style import Style
        from rich.text import Text
        from textual import events
        from textual.app import App, ComposeResult
        from textual.binding import Binding, BindingType
        from textual.containers import Vertical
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

    class PlanTree(Tree[Node]):
        """One grouping's tree, each branch filled in when it first opens.

        A double click opens the node and everything below it, or closes
        them all where the node was open.
        """

        ICON_NODE = CLOSED_MARK
        ICON_NODE_EXPANDED = OPEN_MARK

        def __init__(self, nodes: Sequence[Node], shown: bool, **kwargs: Any):
            super().__init__(Text("plans"), **kwargs)
            self.show_root = False
            self.outputs = shown
            # The ids of the nodes whose children are in the widget.
            self.filled: set[int] = set()
            # The outline nodes, by id, that were open when the o key hid
            # them, to open again when it shows them.
            self.reopen: set[int] = set()
            # The node a click chain began on, and whether it was open then.
            self.pressed: tuple[TreeNode[Node] | None, bool] = (None, False)

            for node in nodes:
                self._add(self.root, node)

            self.root.expand()

        def render_label(
            self, node: TreeNode[Node], base_style: Style, style: Style
        ) -> Text:
            if node.allow_expand:
                return super().render_label(node, base_style, style)

            label = node._label.copy()
            label.stylize(style)

            return Text.assemble((NO_MARK, base_style), label)

        def _add(self, parent: TreeNode[Node], node: Node) -> None:
            label = text(node.label_for(self.outputs))

            if not node.shown(self.outputs):
                parent.add_leaf(label, data=node)
                return

            added = parent.add(label, data=node)

            if id(node) in self.reopen:
                self.reopen.discard(id(node))
                self.fill(added)
                added.expand()

        def fill(self, branch: TreeNode[Node]) -> None:
            """Add ``branch``'s children to the widget, once."""
            if branch.data is None or branch.id in self.filled:
                return

            self.filled.add(branch.id)

            for child in branch.data.shown(self.outputs):
                self._add(branch, child)

        def fill_all(self, branch: TreeNode[Node]) -> None:
            for child in branch.children:
                self.fill(child)
                self.fill_all(child)

        def open_all(self, branch: TreeNode[Node], shown: bool) -> None:
            """Open ``branch`` and everything below it, or close them all."""
            if shown:
                self.fill(branch)
                self.fill_all(branch)
                branch.expand_all()

            else:
                branch.collapse_all()

        async def _on_click(self, event: events.Click) -> None:
            # Runs before Tree's own handler, which a single click is left
            # to. Tree toggles a clicked node through a NodeSelected message
            # still queued when the second click arrives, so the subtree is
            # set after it, from the state the chain began in.
            line = event.style.meta.get("line")
            node = None if line is None else self.get_node_at_line(line)

            if event.chain == 1:
                self.pressed = (node, node is not None and node.is_expanded)
                return

            event.prevent_default()
            first, was_open = self.pressed

            if event.chain == 2 and node is not None and node.allow_expand:
                opened = was_open if first is node else node.is_expanded
                self.call_later(self.open_all, node, not opened)

        def on_tree_node_expanded(self, event: Tree.NodeExpanded[Node]) -> None:
            self.fill(event.node)

        def show_outputs(self, shown: bool) -> None:
            """Add or remove every ``output changes`` branch, in place, so
            the rest of the tree keeps its folds, and recount the lines
            that count them."""
            self.outputs = shown
            self._outputs(self.root)
            # A relabelled line only repaints; Tree has no public way to
            # remeasure its scroll width, which this rebuild does.
            self._invalidate()

        def _outputs(self, branch: TreeNode[Node]) -> None:
            for child in list(branch.children):
                data = child.data

                if data is not None and any(c.outputs for c in data.children):
                    child.allow_expand = bool(data.shown(self.outputs))
                    there = [n for n in child.children if n.data and n.data.outputs]

                    if child.id in self.filled and self.outputs and not there:
                        for node in data.children:
                            if node.outputs:
                                self._add(child, node)

                    if not self.outputs:
                        for node in there:
                            self._remember(node)
                            node.remove()

                if data is not None and data.hidden_label is not None:
                    child.set_label(text(data.label_for(self.outputs)))

                self._outputs(child)

        def _remember(self, branch: TreeNode[Node]) -> None:
            """Note which of ``branch`` and the nodes below it are open."""
            if branch.is_expanded and branch.data is not None:
                self.reopen.add(id(branch.data))

            for child in branch.children:
                self._remember(child)

    # Defined here so the classes, and Textual with them, exist on demand.
    class PlanApp(App[int]):
        TITLE = "tfplan-view"

        # The summary is set apart by its background alone: from the tree
        # above, on $surface, and from the key menu below, on $panel.
        CSS = """
        #trees { height: 1fr; }
        #trees > Tree { height: 1fr; }
        #summary {
            height: auto;
            padding: 0 1;
            background: $primary-background;
        }
        """

        BINDINGS: ClassVar[list[BindingType]] = [
            Binding("g", "toggle_group", group_text(group)),
            Binding("o", "toggle_outputs", outputs_text(outputs)),
            Binding("e", "expand_all", "Expand all"),
            Binding("c", "collapse_all", "Collapse all"),
            Binding("q", "quit", "Quit"),
        ]

        def __init__(self) -> None:
            super().__init__()
            self.configs = tuple(configs)
            self.group: GroupBy = group
            self.outputs = outputs
            self.trees: dict[GroupBy, PlanTree] = {}

        def compose(self) -> ComposeResult:
            yield Vertical(id="trees")
            yield Static(id="summary")
            yield Footer()

        async def on_mount(self) -> None:
            summary = text(summary_segments(summarize(self.configs)))
            self.query_one("#summary", Static).update(summary)
            await self.show(self.group)

        @property
        def current_tree(self) -> PlanTree:
            """The tree showing now."""
            return self.trees[self.group]

        async def show(self, group: GroupBy) -> None:
            """Show ``group``'s tree, building it the first time."""
            if group not in self.trees:
                nodes = outline(self.configs, group=group)
                tree = PlanTree(nodes, self.outputs, id=f"plan-{group}")

                if not nodes:
                    summary = summarize(self.configs)
                    tree.root.add_leaf(Text(empty_text(summary), style="dim"))

                self.trees[group] = tree
                await self.query_one("#trees").mount(tree)

            for name, tree in self.trees.items():
                tree.display = name == group

            self.group = group
            self._describe("g", "toggle_group", group_text(group))
            self.current_tree.focus()

        def _describe(self, key: str, action: str, description: str) -> None:
            # Textual has no public way to change a binding's description;
            # the footer reads it from the app's own binding map. The g and
            # o labels both change this way.
            self._bindings.key_to_bindings[key] = [Binding(key, action, description)]
            self.refresh_bindings()

        async def action_toggle_group(self) -> None:
            await self.show("action" if self.group == "config" else "config")

        def action_toggle_outputs(self) -> None:
            self.outputs = not self.outputs

            for tree in self.trees.values():
                tree.show_outputs(self.outputs)

            self._describe("o", "toggle_outputs", outputs_text(self.outputs))

        def action_expand_all(self) -> None:
            self.current_tree.fill_all(self.current_tree.root)
            self.current_tree.root.expand_all()

        def action_collapse_all(self) -> None:
            # The root is hidden, so it stays open and its children close.
            for child in self.current_tree.root.children:
                child.collapse_all()

    return PlanApp()


def run_interactive(
    configs: Sequence[ConfigPlan], *, group: GroupBy, outputs: bool = False
) -> int:
    """Run the app until the user quits; raises :class:`TextualMissing`."""
    app = make_app(configs, group=group, outputs=outputs)
    app.run()

    return app.return_code or 0
