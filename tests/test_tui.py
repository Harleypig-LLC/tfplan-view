import asyncio
import re
import sys
from importlib.util import find_spec
from pathlib import Path

import pytest

from tfplan_view import tui
from tfplan_view.model import (
    Action,
    Address,
    Change,
    ConfigPlan,
    OutputChange,
    load_config,
)
from tfplan_view.render_tree import render_tree
from tfplan_view.sources import Source
from tfplan_view.summary import summarize

FIXTURES = Path(__file__).parent / "fixtures" / "plans"
CASES = sorted(p.stem for p in FIXTURES.glob("*.json"))
CANARY = "SENSITIVE-CANARY"

needs_textual = pytest.mark.skipif(
    find_spec("textual") is None, reason="needs the `tui` extra (textual)"
)

# Markup Textual would parse in a string label; each must show as written.
MARKUP = ("[bold]", "[/]", "[red]", "[@click=app.quit]")

# The printed tree's branch glyphs, four columns a level.
GLYPHS = re.compile(r"^(?:├── |└── |│   |    )*")


def every_case() -> list[ConfigPlan]:
    """Every fixture, plus a config that failed to plan."""
    configs = [load_config(Source(case, FIXTURES / f"{case}.json")) for case in CASES]

    return [*configs, ConfigPlan(name="broken", failed=True)]


def markup_config() -> ConfigPlan:
    def change(name: str, value: str) -> Change:
        return Change(
            config="[bold]cfg",
            action=Action.CREATE,
            actions=("create",),
            address=Address(
                module=(("[red]mod", None),),
                mode="managed",
                type="t",
                name=name,
                index=None,
                full=f"module.mod.t.{name}",
            ),
            changed=(),
            after={"v": value},
            after_unknown={},
        )

    return ConfigPlan(
        name="[bold]cfg",
        failed=False,
        # Two in the module, so each keeps its name as a node of its own.
        changes=(change("[/]n", "[@click=app.quit]"), change("m", "x")),
    )


def output_only() -> ConfigPlan:
    """A config whose one change is an output."""
    output = OutputChange(
        config="only_outputs",
        name="url",
        action=Action.CREATE,
        actions=("create",),
        after="https://example.test",
        after_unknown=False,
        sensitive=False,
    )

    return ConfigPlan(name="only_outputs", failed=False, outputs=(output,))


# A line of connectors alone: the printed tree's spacer above the output
# changes, which the interactive tree does not draw.
SPACER = re.compile(r"^[│ ]+$")


def plain(label) -> str:
    return "".join(text for text, _ in label)


def printed(configs, group, outputs=True) -> list[str]:
    """The printed tree's lines with ``--detailed``, glyphs and spacer lines
    stripped."""
    text = render_tree(
        configs, group=group, detailed=True, color=False, outputs=outputs, width=None
    )
    tree, _, _ = text.rpartition("\n\nSummary: ")

    return [
        GLYPHS.sub("", line) for line in tree.splitlines() if not SPACER.match(line)
    ]


# --- the outline: no Textual needed ----------------------------------------


@pytest.mark.parametrize("group", ["config", "action"])
@pytest.mark.parametrize("outputs", [False, True])
def test_outline_reads_as_the_printed_detailed_tree(group, outputs):
    # Requirement 1. Breaks if the outline is built from anything but
    # object_tree: the old path tree quoted keys, drew no labels and no diffs.
    configs = every_case()
    nodes = tui.outline(configs, group=group)
    labels = [plain(node.label_for(outputs)) for node in tui.walk(nodes, outputs)]

    assert len(labels) > 100
    assert labels == printed(configs, group, outputs)


def test_outline_holds_no_canary():
    assert CANARY in (FIXTURES / "sensitive.json").read_text(encoding="utf-8")

    nodes = tui.outline(every_case(), group="config")
    labels = [node.plain for node in tui.walk(nodes, True)]

    # Always detailed, so the sensitive fixture's masked values are shown.
    assert any("<masked new data>" in label for label in labels)
    assert not [label for label in labels if CANARY in label]


def test_outline_marks_only_the_outputs_branch():
    # A module call may be named "outputs" too; the flag, not the label,
    # says which branch is the outputs.
    ordinary = load_config(Source("o", FIXTURES / "ordinary.json"))
    (node,) = tui.outline([ordinary], group="config")

    assert [c.plain for c in node.children if c.outputs] == ["output changes"]
    assert node.children[-1].outputs
    assert not any(c.outputs for c in node.shown(False))


# --- output changes set apart (#66) ----------------------------------------

OUTPUT_CHANGES = "output changes"


def sensitive() -> ConfigPlan:
    return load_config(Source("s", FIXTURES / "sensitive.json"))


def module_named_outputs() -> ConfigPlan:
    """``ordinary`` with its module call ``modules`` renamed ``outputs``."""
    plan = load_config(Source("x", FIXTURES / "ordinary.json"))

    def renamed(change: Change) -> Change:
        module = tuple(
            ("outputs" if name == "modules" else name, key)
            for name, key in change.address.module
        )
        address = change.address.model_copy(update={"module": module})

        return change.model_copy(update={"address": address})

    return plan.model_copy(update={"changes": tuple(map(renamed, plan.changes))})


@pytest.mark.parametrize("group", ["config", "action"])
def test_outline_dims_the_output_changes_label_only(group):
    # Red if the branch keeps the plain style, or the old label.
    nodes = list(tui.walk(tui.outline([sensitive()], group=group), True))
    branches = [n for n in nodes if n.outputs]
    resources = [n for n in nodes if n.plain.startswith("terraform_data.")]

    assert [n.label for n in branches] == [((OUTPUT_CHANGES, "dim"),)]
    assert len(resources) == 5
    assert all(n.label[0][1] is None for n in resources)


def test_outline_tells_a_module_called_outputs_from_the_output_changes():
    (node,) = tui.outline([module_named_outputs()], group="config")

    assert [(c.plain, c.outputs) for c in node.children] == [
        ("outputs", False),
        ("terraform_data.copy  (create)", False),
        (OUTPUT_CHANGES, True),
    ]


def test_outline_lists_changed_configs_first_then_the_rest_by_name():
    # Requirement 6. Breaks if the interface keeps the given order.
    def plain(name, failed=False):
        return ConfigPlan(name=name, failed=failed)

    changed = load_config(Source("zz", FIXTURES / "modules.json"))
    configs = [plain("quiet"), plain("b_broken", failed=True), changed, plain("A")]

    tops = [n.plain for n in tui.outline(configs, group="config")]

    assert tops == [
        "zz  +5 ~1 -1",
        "A  no change",
        "b_broken  FAILED: did not plan",
        "quiet  no change",
    ]


def test_outline_marks_failed_config():
    (node,) = tui.outline([ConfigPlan(name="broken", failed=True)], group="config")

    assert node.plain == "broken  FAILED: did not plan"
    assert ("FAILED: did not plan", tui.FAILED_STYLE) in node.label


def test_outline_escapes_control_characters():
    hostile = markup_config().model_copy(update={"name": "a\nb\x1b[2J"})

    (node,) = tui.outline([hostile], group="config")

    assert node.plain.startswith("a\\nb\\x1b[2J")


def test_summary_counts_and_names_no_config():
    # Requirement 7, as the operator added to it: counts only, and the
    # no-change part reads "with no change". Breaks on Summary.parts().
    configs = [
        ConfigPlan(name="broken", failed=True),
        *(ConfigPlan(name=f"quiet{i}", failed=False) for i in range(3)),
        load_config(Source("m", FIXTURES / "modules.json")),
    ]
    summary = summarize(configs)
    segments = tui.summary_segments(summary)

    assert "".join(t for t, _ in segments) == (
        "Summary: 1 failed; 1 with changes (+5 ~1 -1); 3 with no change"
    )
    assert ("1 failed", tui.FAILED_STYLE) in segments
    # The printed summary line still names them.
    assert "1 failed (broken)" in summary.line()
    assert summary.line().endswith("; 3 no change (quiet0, quiet1, quiet2)")


class Refuse:
    """A finder that makes importing ``name`` fail as a missing module."""

    def __init__(self, name: str, error: type[ImportError] = ModuleNotFoundError):
        self.name = name
        self.error = error

    def find_spec(self, name, path=None, target=None):
        if name == self.name:
            raise self.error(f"No module named {name!r}", name=name)

        return None


def refuse(monkeypatch, name, *forget, error: type[ImportError] = ModuleNotFoundError):
    """Make ``name`` unimportable, dropping it and ``forget`` from the cache."""
    for module in (name, *forget):
        monkeypatch.delitem(sys.modules, module, raising=False)

    monkeypatch.setattr(sys, "meta_path", [Refuse(name, error), *sys.meta_path])


@pytest.mark.parametrize(
    ("name", "forget"), [("textual", ("textual.app",)), ("rich", ("rich.text",))]
)
def test_run_interactive_without_textual(monkeypatch, name, forget):
    refuse(monkeypatch, name, *forget)

    with pytest.raises(tui.TextualMissing) as info:
        tui.run_interactive(every_case(), group="config")

    assert "pip install 'tfplan-view[tui]'" in str(info.value)


@needs_textual
def test_other_import_errors_surface(monkeypatch):
    # Textual is there but one of its modules is broken: not a missing extra.
    refuse(monkeypatch, "textual.widgets.tree", error=ImportError)

    with pytest.raises(ImportError) as info:
        tui.make_app(every_case(), group="config")

    assert not isinstance(info.value, tui.TextualMissing)
    assert "textual.widgets.tree" in str(info.value)


def test_empty_text_names_failures():
    quiet = ConfigPlan(name="quiet", failed=False)
    failed = [ConfigPlan(name="a", failed=True), ConfigPlan(name="b\n", failed=True)]

    assert tui.empty_text(summarize([quiet])) == tui.EMPTY_TEXT
    assert tui.empty_text(summarize([quiet, *failed])) == (
        "No changes in the configs that planned; 2 failed: a, b\\n"
    )


# --- the app, driven by a Pilot --------------------------------------------


def run(app, steps):
    """Run ``app`` headless, call ``steps(pilot)``, and return its result."""

    async def main():
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            return await steps(pilot)

    return asyncio.run(main())


def walk(node):
    for child in node.children:
        yield child
        yield from walk(child)


def labels(app) -> list[str]:
    return [node.label.plain for node in walk(app.current_tree.root)]


def top_labels(app) -> list[str]:
    return [node.label.plain for node in app.current_tree.root.children]


def status(app) -> str:
    return str(app.query_one("#summary").render())


def menu(app) -> dict[str, str]:
    from textual.widgets._footer import FooterKey

    return {key.key: key.description for key in app.query(FooterKey)}


def screen_lines(tree) -> list[str]:
    return [tree.render_line(y).text.rstrip() for y in range(tree.size.height)]


def find(app, prefix):
    return next(
        n for n in walk(app.current_tree.root) if n.label.plain.startswith(prefix)
    )


async def expand_all(pilot):
    await pilot.press("e")
    await pilot.pause()


@needs_textual
@pytest.mark.parametrize("group", ["config", "action"])
def test_app_shows_the_printed_detailed_tree(group):
    # Requirement 1, through the widget: every node, once opened.
    configs = every_case()
    app = tui.make_app(configs, group=group, outputs=True)

    async def steps(pilot):
        await expand_all(pilot)
        return labels(app)

    assert run(app, steps) == printed(configs, group)


@needs_textual
def test_app_opens_collapsed_one_line_per_config_in_one_column():
    # Requirements 4 and 5. Breaks if a branch opens expanded, or if the
    # expand marker is drawn before the label, as Textual draws it.
    configs = every_case()
    app = tui.make_app(configs, group="config")

    async def steps(pilot):
        tops = app.current_tree.root.children
        return (
            [n.is_expanded for n in tops],
            [n.label.plain for n in tops],
            screen_lines(app.current_tree),
        )

    expanded, tops, lines = run(app, steps)

    assert len(tops) == len(configs)
    assert not any(expanded)
    shown = [line for line in lines if line]
    assert len(shown) == len(configs)

    # Each line is a marker, or a blank as wide where the config cannot
    # open, then its config's label, so every name starts in one column.
    width = len(tui.CLOSED_MARK)

    for line, top in zip(shown, tops, strict=True):
        assert line[width:].startswith(top)

    assert shown[0].startswith(tui.CLOSED_MARK)
    assert shown[-2] == "  broken  FAILED: did not plan"
    assert shown[-1] == "  no_changes  no change"


@needs_textual
def test_a_marker_or_its_blank_comes_first_at_every_depth():
    app = tui.make_app(every_case(), group="config")

    async def steps(pilot):
        await expand_all(pilot)
        return screen_lines(app.current_tree)

    lines = [GLYPHS.sub("", line) for line in run(app, steps) if line]
    marks = {line[:2] for line in lines}

    # Every line, branch or leaf, at any depth: a marker or its blank, then
    # the label, so siblings start in one column.
    assert len(lines) > 30
    assert marks == {tui.OPEN_MARK, tui.NO_MARK}
    assert all(line[2] != " " for line in lines)


@needs_textual
def test_children_are_added_only_when_their_branch_opens():
    # Requirement 2's second half. Breaks if every node is added up front.
    app = tui.make_app(every_case(), group="config")

    async def steps(pilot):
        before = [len(n.children) for n in app.current_tree.root.children]
        modules = find(app, "modules")
        modules.expand()
        await pilot.pause()
        below = [len(n.children) for n in modules.children]
        return before, len(modules.children), below

    before, opened, below = run(app, steps)

    assert not any(before)
    assert opened > 0
    assert not any(below)


@needs_textual
def test_switching_the_grouping_rebuilds_nothing(monkeypatch):
    # Requirement 2. Breaks if g clears and refills a tree, or builds the
    # outline again.
    built = []
    real = tui.outline

    def counting(configs, *, group):
        built.append(group)
        return real(configs, group=group)

    monkeypatch.setattr(tui, "outline", counting)
    app = tui.make_app(every_case(), group="config")

    async def steps(pilot):
        first = app.current_tree
        nodes = list(first.root.children)
        await pilot.press("g")
        second = app.current_tree
        await pilot.press("g", "g")
        return first, nodes, second, app.current_tree, list(first.root.children)

    first, nodes, second, again, later = run(app, steps)

    assert built == ["config", "action"]
    assert first is not second
    assert again is second
    assert all(a is b for a, b in zip(later, nodes, strict=True))


@needs_textual
def test_g_shows_the_other_grouping_and_names_it_in_the_menu():
    app = tui.make_app(every_case(), group="config")

    async def steps(pilot):
        before = top_labels(app), menu(app)
        await pilot.press("g")
        after = top_labels(app), menu(app)
        await pilot.press("g")
        return before, after, (top_labels(app), menu(app))

    (tops, keys), (action_tops, action_keys), back = run(app, steps)

    assert tops[0].startswith("empty_unknown")
    assert [label.split()[0] for label in action_tops][:2] == ["create", "update"]
    assert keys["g"] == "Group: config"
    assert action_keys["g"] == "Group: action"
    assert back == (tops, keys)


@needs_textual
def test_the_menu_has_outputs_and_no_detail():
    # Requirement 8. Breaks if d Detail comes back, or o goes.
    app = tui.make_app(every_case(), group="config")

    async def steps(pilot):
        keys = menu(app)
        before = labels(app)
        await pilot.press("d")
        return keys, before, labels(app)

    keys, before, after = run(app, steps)

    assert list(keys)[:5] == ["g", "o", "e", "c", "q"]
    assert keys["o"] == "Show Outputs"
    assert "d" not in keys
    assert after == before


@needs_textual
@pytest.mark.parametrize("outputs", [False, True])
def test_the_outputs_key_says_what_it_will_do(outputs):
    # Breaks if the o label is fixed, or not updated on each toggle.
    app = tui.make_app(every_case(), group="config", outputs=outputs)

    async def steps(pilot):
        first = menu(app)["o"]
        await pilot.press("o")
        second = menu(app)["o"]
        await pilot.press("o")
        return first, second, menu(app)["o"]

    first, second, third = run(app, steps)
    shown, hidden = "Hide Outputs", "Show Outputs"

    assert first == (shown if outputs else hidden)
    assert second == (hidden if outputs else shown)
    assert third == first


@needs_textual
def test_o_toggles_the_outputs_and_keeps_the_folds():
    app = tui.make_app(every_case(), group="config")

    def children(prefix):
        return [n.label.plain for n in find(app, prefix).children]

    async def steps(pilot):
        find(app, "ordinary").expand()
        find(app, "modules").expand()
        await pilot.pause()
        hidden = children("ordinary")
        await pilot.press("o")
        shown = children("ordinary")
        modules_open = find(app, "modules").is_expanded
        await pilot.press("o")
        return hidden, shown, modules_open, children("ordinary")

    hidden, shown, modules_open, again = run(app, steps)

    assert "output changes" not in hidden
    assert shown == [*hidden, "output changes"]
    assert modules_open
    assert again == hidden


@needs_textual
def test_outputs_flag_starts_with_outputs_shown():
    app = tui.make_app(every_case(), group="config", outputs=True)

    async def steps(pilot):
        node = find(app, "ordinary")
        node.expand()
        await pilot.pause()
        return [n.label.plain for n in node.children]

    assert run(app, steps)[-1] == "output changes"


@needs_textual
def test_a_config_changing_only_outputs_opens_once_they_are_shown():
    app = tui.make_app([output_only()], group="config")

    async def steps(pilot):
        node = app.current_tree.root.children[0]
        closed = node.allow_expand
        await pilot.press("o")
        node.expand()
        await pilot.pause()
        return closed, node.allow_expand, [n.label.plain for n in node.children]

    closed, opens, below = run(app, steps)

    assert not closed
    assert opens
    assert below == ["output changes"]


@pytest.mark.parametrize("group", ["config", "action"])
def test_an_output_only_line_has_a_note_for_while_outputs_are_hidden(group):
    # Red if the hidden label still counts the outputs, or is not dim.
    top = tui.outline([output_only()], group=group)[0]
    lines = [top] if group == "config" else [top, top.children[0]]

    for node in lines:
        assert node.plain.endswith("  outputs=1")
        assert node.hidden_label is not None
        assert node.hidden_label[-1] == (tui.OUTPUT_CHANGES_ONLY, "dim")


def test_a_line_without_output_changes_has_one_label():
    # Red if every line gets a second label whether it counts outputs or not.
    plan = sensitive().model_copy(update={"outputs": ()})
    nodes = tui.outline([plan], group="action")

    assert all(n.hidden_label is None for n in tui.walk(nodes, True))


@needs_textual
@pytest.mark.parametrize("group", ["config", "action"])
@pytest.mark.parametrize("outputs", [False, True])
def test_the_line_counts_follow_the_o_key(group, outputs):
    # Red if the labels are drawn once and not redrawn on the toggle, or
    # if --outputs does not set the starting labels.
    app = tui.make_app([output_only(), sensitive()], group=group, outputs=outputs)

    def counted() -> list[str]:
        # The config lines, or the action lines and their bucket lines.
        tops = list(app.current_tree.root.children)
        below = [c for t in tops for c in t.children] if group == "action" else []

        return [n.label.plain for n in [*tops, *below]]

    async def steps(pilot):
        await expand_all(pilot)
        first, before = counted(), labels(app)
        await pilot.press("o")
        await pilot.pause()
        second = counted()
        await pilot.press("o")
        await pilot.pause()
        return first, second, counted(), before, labels(app)

    first, second, third, before, after = run(app, steps)
    shown, hidden = (first, second) if outputs else (second, first)

    assert any(ln.endswith(" outputs=1") for ln in shown)
    assert not [ln for ln in hidden if "outputs=" in ln]
    assert any(ln.endswith("  output changes only") for ln in hidden)
    assert not [ln for ln in shown if "output changes only" in ln]
    assert third == first
    # Every node, the output changes open beneath them included (#75).
    assert after == before


@pytest.mark.parametrize("group", ["config", "action"])
def test_a_real_plan_changing_only_outputs_reads_the_note(group):
    # The outputs_only fixture. Red if its lines keep their outputs=N count
    # with the outputs hidden, or lose it with them shown.
    plan = load_config(Source("outputs_only", FIXTURES / "outputs_only.json"))
    tops = tui.outline([plan], group=group)
    lines = (
        [*tops, *(c for t in tops for c in t.children)] if group == "action" else tops
    )

    hidden = [plain(n.label_for(False)) for n in lines]
    shown = [plain(n.label_for(True)) for n in lines]

    if group == "config":
        assert hidden == ["outputs_only  output changes only"]
        assert shown == ["outputs_only  outputs=3"]

    else:
        assert hidden == [
            "create  output changes only",
            "update  output changes only",
            "delete  output changes only",
            *["outputs_only  output changes only"] * 3,
        ]
        assert shown == [
            "create  outputs=1",
            "update  outputs=1",
            "delete  outputs=1",
            *["outputs_only  outputs=1"] * 3,
        ]


@needs_textual
@pytest.mark.parametrize("group", ["config", "action"])
@pytest.mark.parametrize("outputs", [False, True])
def test_the_scroll_width_follows_the_labels_o_changes(group, outputs):
    # Red if the tree keeps the width it had before o relabelled its
    # collapsed lines, which leaves a longer line's end out of reach.
    plan = load_config(Source("outputs_only", FIXTURES / "outputs_only.json"))

    def width(shown, press):
        app = tui.make_app([plan], group=group, outputs=shown)

        async def main():
            # Narrower than the longer labels, so the width is the scroll's.
            async with app.run_test(size=(30, 12)) as pilot:
                await pilot.pause()

                if press:
                    await pilot.press("o")
                    await pilot.pause()

                return app.current_tree.virtual_size.width

        return asyncio.run(main())

    assert width(outputs, press=True) == width(not outputs, press=False)
    assert width(True, press=False) != width(False, press=False)


@needs_textual
def test_the_app_summary_counts_outputs_either_way():
    # Red if the summary bar follows the o key too.
    app = tui.make_app([output_only()], group="config")

    async def steps(pilot):
        before = status(app)
        await pilot.press("o")
        await pilot.pause()
        return before, status(app)

    before, after = run(app, steps)

    assert "outputs=1" in before
    assert after == before


def ordinary() -> ConfigPlan:
    return load_config(Source("o", FIXTURES / "ordinary.json"))


def child(node, prefix):
    return next(n for n in node.children if n.label.plain.startswith(prefix))


@needs_textual
@pytest.mark.parametrize("group", ["config", "action"])
@pytest.mark.parametrize("opened", ["none", "branch", "inner"])
def test_o_twice_keeps_the_output_changes_folds(group, opened):
    # Red if the branch, or an output open beneath it, comes back closed
    # after o hides and shows it, or a closed one comes back open.
    app = tui.make_app([ordinary()], group=group, outputs=True)

    def config():
        top = app.current_tree.root.children[0]

        return top if group == "config" else child(top, "o ")

    async def steps(pilot):
        if group == "action":
            app.current_tree.root.children[0].expand()
            await pilot.pause()

        config().expand()
        await pilot.pause()

        if opened != "none":
            child(config(), OUTPUT_CHANGES).expand()
            await pilot.pause()

        if opened == "inner":
            child(child(config(), OUTPUT_CHANGES), "modules").expand()
            await pilot.pause()

        await pilot.press("o")
        await pilot.press("o")
        await pilot.pause()
        branch = child(config(), OUTPUT_CHANGES)
        inner = branch.children and child(branch, "modules")

        return (
            branch.is_expanded,
            bool(inner) and inner.is_expanded,
            bool(inner) and any(c.is_expanded for c in inner.children),
        )

    branch, inner, below = run(app, steps)

    assert branch == (opened != "none")
    assert inner == (opened == "inner")
    assert not below


def children_of(app, prefix):
    return [n.label.plain for n in find(app, prefix).children]


@needs_textual
def test_output_changes_open_closed_and_dim_as_the_last_child():
    app = tui.make_app([sensitive()], group="config", outputs=True)

    async def steps(pilot):
        find(app, "s ").expand()
        await pilot.pause()
        branch = find(app, OUTPUT_CHANGES)
        closed = branch is find(app, "s ").children[-1], branch.is_expanded
        styles = {str(span.style) for span in branch.label.spans}
        lines = screen_lines(app.current_tree)
        branch.expand()
        await pilot.pause()
        return closed, styles, lines, children_of(app, OUTPUT_CHANGES)

    (last, expanded), styles, lines, below = run(app, steps)

    assert last
    assert not expanded
    assert styles == {"dim"}
    assert lines[6].endswith(f"{tui.CLOSED_MARK}{OUTPUT_CHANGES}")
    assert below == ["secret_out = <masked old data> → <masked new data>  (update)"]


@needs_textual
def test_o_adds_the_output_changes_closed_and_keeps_the_cursor():
    # Red if o rebuilds the config's children, or adds the branch open.
    app = tui.make_app([sensitive()], group="config")

    async def steps(pilot):
        find(app, "s ").expand()
        await pilot.pause()
        hidden = children_of(app, "s ")
        cursor = find(app, "terraform_data.in_map")
        app.current_tree.move_cursor(cursor)
        await pilot.pause()
        await pilot.press("o")
        shown = children_of(app, "s ")
        state = (
            find(app, OUTPUT_CHANGES).is_expanded,
            app.current_tree.cursor_node is cursor,
            find(app, "s ").is_expanded,
        )
        await pilot.press("o")
        return hidden, shown, state, children_of(app, "s ")

    hidden, shown, (branch_open, same_cursor, s_open), again = run(app, steps)

    assert OUTPUT_CHANGES not in hidden
    assert shown == [*hidden, OUTPUT_CHANGES]
    assert not branch_open
    assert same_cursor
    assert s_open
    assert again == hidden


@needs_textual
@pytest.mark.parametrize("followed", [False, True], ids=["last", "followed"])
@pytest.mark.parametrize("where", ["on", "inside"])
def test_o_moves_a_cursor_in_the_output_changes_to_a_line_still_showing(
    where, followed
):
    # Red if hiding the branch leaves the cursor on a removed node, or on
    # no line, or if showing it again moves the cursor off that line. With
    # a config after the branch, the cursor can land below it, so keeping
    # the line number rather than the node would move it back onto it.
    configs = [sensitive(), ordinary()] if followed else [sensitive()]
    app = tui.make_app(configs, group="config", outputs=True)

    async def steps(pilot):
        tree = app.current_tree
        find(app, "s ").expand()
        await pilot.pause()
        branch = find(app, OUTPUT_CHANGES)

        if where == "inside":
            branch.expand()
            await pilot.pause()

        cursor = branch if where == "on" else branch.children[0]
        tree.move_cursor(cursor)
        await pilot.pause()
        assert tree.cursor_node is cursor

        await pilot.press("o")
        await pilot.pause()
        moved = tree.cursor_node
        hidden = (
            moved is not cursor,
            moved in list(walk(tree.root)),
            tree.get_node_at_line(tree.cursor_line) is moved,
        )
        await pilot.press("o")
        await pilot.pause()

        return hidden, tree.cursor_node is moved

    (off, attached, on_its_line), stayed = run(app, steps)

    assert off
    assert attached
    assert on_its_line
    assert stayed


@needs_textual
def test_o_removes_the_output_changes_not_a_module_called_outputs():
    app = tui.make_app([module_named_outputs()], group="config", outputs=True)

    async def steps(pilot):
        find(app, "x ").expand()
        await pilot.pause()
        shown = children_of(app, "x ")
        await pilot.press("o")
        return shown, children_of(app, "x ")

    shown, hidden = run(app, steps)

    assert shown == ["outputs", "terraform_data.copy  (create)", OUTPUT_CHANGES]
    assert hidden == ["outputs", "terraform_data.copy  (create)"]


@needs_textual
def test_the_output_changes_label_carries_without_colour(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    app = tui.make_app([sensitive()], group="config", outputs=True)

    async def steps(pilot):
        find(app, "s ").expand()
        await pilot.pause()
        return screen_lines(app.current_tree)

    lines = run(app, steps)

    assert lines[6].endswith(f"{tui.CLOSED_MARK}{OUTPUT_CHANGES}")


@needs_textual
def test_the_summary_counts_and_is_set_apart():
    # Requirement 7, with the operator's later change: no rule above or
    # below it; a background shared with neither the tree nor the menu.
    configs = [
        *every_case(),
        ConfigPlan(name="quiet_a", failed=False),
        ConfigPlan(name="quiet_b", failed=False),
    ]
    app = tui.make_app(configs, group="config")

    async def steps(pilot):
        summary = app.query_one("#summary")
        footer = app.query_one("Footer")
        return (
            status(app),
            summary.styles.border_top[0],
            summary.styles.border_bottom[0],
            summary.styles.background,
            footer.styles.background,
            app.current_tree.styles.background,
        )

    line, top, bottom, background, menu_background, tree_background = run(app, steps)

    assert line.startswith("Summary: 1 failed; 11 with changes (")
    assert line.endswith("; 3 with no change")
    for name in ("broken", "no_changes", "quiet_a"):
        assert name not in line
    assert top in ("", "none", "hidden")
    assert bottom in ("", "none", "hidden")
    assert background != menu_background
    assert background != tree_background


def subtree(node):
    return [n for n in walk(node) if n.allow_expand]


@needs_textual
def test_a_double_click_opens_the_whole_subtree_then_closes_it():
    # Feedback 2. Breaks without the Click handler: a double click then
    # toggles one level twice. Children are filled before the full open.
    app = tui.make_app(every_case(), group="config")

    async def steps(pilot):
        modules = find(app, "modules")
        # Column 4 is on the name, not the marker.
        at = (4, modules.line)
        await pilot.click(app.current_tree, offset=at, times=2)
        await pilot.pause()
        opened = modules.is_expanded, [n.is_expanded for n in subtree(modules)]
        others = [
            n.is_expanded for n in app.current_tree.root.children if n is not modules
        ]
        await pilot.click(app.current_tree, offset=at, times=2)
        await pilot.pause()
        closed = modules.is_expanded, [n.is_expanded for n in subtree(modules)]
        return opened, others, closed

    (top, below), others, (top_after, below_after) = run(app, steps)

    assert top
    assert len(below) > 5
    assert all(below)
    assert not any(others)
    assert not top_after
    assert not any(below_after)


@needs_textual
def test_a_single_click_opens_one_level():
    app = tui.make_app(every_case(), group="config")

    async def steps(pilot):
        modules = find(app, "modules")
        await pilot.click(app.current_tree, offset=(4, modules.line))
        await pilot.pause()
        return modules.is_expanded, [n.is_expanded for n in subtree(modules)]

    top, below = run(app, steps)

    assert top
    assert below
    assert not any(below)


@needs_textual
def test_expand_and_collapse_all():
    app = tui.make_app(every_case(), group="config")

    def expanded(node):
        return [n.is_expanded for n in walk(node) if n.allow_expand]

    async def steps(pilot):
        await expand_all(pilot)
        opened = expanded(app.current_tree.root)
        await pilot.press("c")
        closed = expanded(app.current_tree.root)
        return opened, closed, app.current_tree.root.is_expanded

    opened, closed, root_open = run(app, steps)

    assert len(opened) > 50
    assert all(opened)
    assert not any(closed)
    assert root_open


@needs_textual
@pytest.mark.parametrize("keys", [(), ("o",), ("g",), ("g", "o")])
def test_no_canary_in_any_node(keys):
    app = tui.make_app(every_case(), group="config")

    async def steps(pilot):
        await pilot.press(*keys)
        await expand_all(pilot)
        return labels(app), status(app)

    every, line = run(app, steps)

    # A floor, so an empty walk cannot pass.
    assert len(every) > 100
    assert any("<masked new data>" in label for label in every)
    assert not [label for label in every if CANARY in label]
    assert CANARY not in line


@needs_textual
def test_markup_in_plan_text_renders_literally():
    broken = ConfigPlan(name="[red]broken", failed=True)
    app = tui.make_app([markup_config(), broken], group="config")

    async def steps(pilot):
        await expand_all(pilot)
        return labels(app), app.export_screenshot()

    every, screen = run(app, steps)

    joined = "\n".join(every)
    assert "[bold]cfg  +2" in joined
    assert "[red]mod" in joined
    assert "[/]n" in joined
    assert "v = [@click=app.quit]" in joined
    assert "[red]broken  FAILED: did not plan" in joined

    # What reaches the screen too, not only the label objects.
    for text in ("[bold]cfg", "[red]mod", "[/]n", "[@click=app.quit]", "[red]broken"):
        assert text in screen


@needs_textual
def test_q_quits():
    app = tui.make_app(every_case(), group="config")

    async def steps(pilot):
        await pilot.press("q")
        await pilot.pause()
        return app.is_running

    assert run(app, steps) is False
    assert (app.return_code or 0) == 0


@needs_textual
def test_empty_action_view_says_what_failed():
    configs = [
        ConfigPlan(name="quiet", failed=False),
        ConfigPlan(name="broken", failed=True),
    ]
    app = tui.make_app(configs, group="action")

    async def steps(pilot):
        return labels(app)

    assert run(app, steps) == [
        "No changes in the configs that planned; 1 failed: broken"
    ]


@needs_textual
def test_switching_the_grouping_keeps_folds_and_cursor():
    app = tui.make_app(every_case(), group="config")

    async def steps(pilot):
        find(app, "every_action").expand()
        await pilot.pause()
        modules = find(app, "modules")
        app.current_tree.move_cursor(modules)
        await pilot.pause()
        assert app.current_tree.cursor_node is modules

        await pilot.press("g", "g")
        await pilot.pause()

        return (
            find(app, "every_action").is_expanded,
            find(app, "modules").is_expanded,
            app.current_tree.cursor_node.label.plain,
        )

    opened, other, cursor = run(app, steps)

    assert opened is True
    assert other is False
    assert cursor.startswith("modules")


@needs_textual
def test_o_and_g_twice_bring_the_output_changes_back_open():
    # Red if the output changes branch comes back closed after o hides it,
    # g shows the other grouping, o shows the outputs there, and g returns.
    app = tui.make_app([sensitive()], group="config", outputs=True)

    async def steps(pilot):
        find(app, "s ").expand()
        await pilot.pause()
        find(app, OUTPUT_CHANGES).expand()
        await pilot.pause()

        await pilot.press("o", "g", "o", "g")
        await pilot.pause()

        branches = [
            n
            for n in walk(app.current_tree.root)
            if n.label.plain.startswith(OUTPUT_CHANGES)
        ]

        return app.group, [n.is_expanded for n in branches]

    group, opened = run(app, steps)

    assert group == "config"
    assert opened, "no output changes branch after o, g, o, g"
    assert opened == [True]


@needs_textual
def test_long_labels_scroll_horizontally():
    app = tui.make_app(every_case(), group="config")

    async def steps(pilot):
        await expand_all(pilot)
        tree = app.current_tree
        widest = max(len(label) for label in labels(app))
        before = tree.scroll_x
        tree.scroll_right(animate=False)
        await pilot.pause()
        return widest, tree.size.width, tree.max_scroll_x, before, tree.scroll_x

    widest, width, max_x, before, after = run(app, steps)

    # The fixtures hold a label wider than the 120-column test window.
    assert widest > width
    assert max_x > 0
    assert after > before
