import asyncio
import sys
from importlib.util import find_spec
from pathlib import Path

import pytest

from tfplan_view import tui
from tfplan_view.model import Action, Address, Change, ConfigPlan, load_config
from tfplan_view.sources import Source
from tfplan_view.summary import group_configs, printable, summarize

FIXTURES = Path(__file__).parent / "fixtures" / "plans"
CASES = sorted(p.stem for p in FIXTURES.glob("*.json"))
CANARY = "SENSITIVE-CANARY"

needs_textual = pytest.mark.skipif(
    find_spec("textual") is None, reason="needs the `tui` extra (textual)"
)

# Markup Textual would parse in a string label; each must show as written.
MARKUP = ("[bold]", "[/]", "[red]", "[@click=app.quit]")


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
        changes=(change("[/]n", "[@click=app.quit]"),),
    )


def plain_labels(nodes) -> list[str]:
    out = []

    for node in nodes:
        out.append(node.plain)
        out += plain_labels(node.children)

    return out


# --- the outline: no Textual needed ----------------------------------------


@pytest.mark.parametrize("group", ["config", "action"])
@pytest.mark.parametrize("detailed", [False, True])
def test_outline_holds_no_canary(group, detailed):
    assert CANARY in (FIXTURES / "sensitive.json").read_text(encoding="utf-8")

    labels = plain_labels(tui.outline(every_case(), group=group, detailed=detailed))

    # A detailed outline of the sensitive fixture shows its masked values.
    assert any("<masked new data>" in label for label in labels) == detailed
    assert not [label for label in labels if CANARY in label]


def test_outline_nests_like_the_text_tree():
    nodes = tui.outline(
        [load_config(Source("m", FIXTURES / "modules.json"))],
        group="config",
        detailed=False,
    )

    (config,) = nodes
    assert config.plain == "m  +5 ~1 -1"
    assert [n.plain for n in config.children] == ["create", "update", "delete"]

    hosts = config.children[0].children[0]
    assert hosts.plain == "hosts"
    assert hosts.children[0].plain == "b.example"
    assert [n.plain for n in hosts.children[0].children] == [
        "boot_disk",
        "firewall",
        "instance",
        "disks",
    ]


def test_outline_action_grouping_puts_actions_on_top():
    nodes = tui.outline(every_case(), group="action", detailed=False)

    tops = [n.plain.split()[0] for n in nodes]
    assert tops[:4] == ["create", "update", "replace", "delete"]
    # Failed and clean configs are in the summary only, as in the text tree.
    assert "broken" not in "".join(plain_labels(nodes))


def test_outline_marks_failed_config():
    (node,) = tui.outline(
        [ConfigPlan(name="broken", failed=True)], group="config", detailed=False
    )

    assert node.plain == "broken  FAILED: did not plan"
    assert (("FAILED: did not plan", tui.FAILED_STYLE)) in node.label


def test_outline_escapes_control_characters():
    config = markup_config()
    hostile = config.model_copy(update={"name": "a\nb\x1b[2J"})

    (node,) = tui.outline([hostile], group="config", detailed=False)

    assert node.plain.startswith("a\\nb\\x1b[2J")


class Refuse:
    """A finder that makes importing ``name`` fail as a missing module."""

    def __init__(self, name: str, error: type[ImportError] = ModuleNotFoundError):
        self.name = name
        self.error = error

    def find_spec(self, name, path=None, target=None):
        if name == self.name:
            raise self.error(f"No module named {name!r}", name=name)

        return None


def refuse(monkeypatch, name, *forget, error=ModuleNotFoundError):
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
        tui.run_interactive(every_case(), group="config", detailed=False)

    assert "pip install 'tfplan-view[tui]'" in str(info.value)


@needs_textual
def test_other_import_errors_surface(monkeypatch):
    # Textual is there but one of its modules is broken: not a missing extra.
    refuse(monkeypatch, "textual.widgets.tree", error=ImportError)

    with pytest.raises(ImportError) as info:
        tui.make_app(every_case(), group="config", detailed=False)

    assert not isinstance(info.value, tui.TextualMissing)
    assert "textual.widgets.tree" in str(info.value)


def test_empty_text_names_failures():
    clean = ConfigPlan(name="quiet", failed=False)
    failed = [ConfigPlan(name="a", failed=True), ConfigPlan(name="b\n", failed=True)]

    assert tui.empty_text(summarize([clean])) == tui.EMPTY_TEXT
    assert tui.empty_text(summarize([clean, *failed])) == (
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


def tree_of(app):
    return app.query_one("#plan")


def walk(node):
    for child in node.children:
        yield child
        yield from walk(child)


def labels(app) -> list[str]:
    return [node.label.plain for node in walk(tree_of(app).root)]


def top_labels(app) -> list[str]:
    return [node.label.plain for node in tree_of(app).root.children]


def status(app) -> str:
    return str(app.query_one("#status").render())


@needs_textual
def test_app_opens_on_fixtures():
    app = tui.make_app(every_case(), group="config", detailed=False)

    async def steps(pilot):
        return top_labels(app), status(app)

    tops, line = run(app, steps)

    # One top-level line per group, as the shared layer groups them.
    def expected(group):
        if group.failed:
            state = "FAILED: did not plan"
        elif group.clean:
            state = "clean"
        else:
            state = group.counts.text()

        return f"{printable(group.label)}  {state}"

    assert tops == [expected(g) for g in group_configs(every_case(), "config")]
    assert "broken  FAILED: did not plan" in tops
    assert "Summary: 1 failed (broken);" in line
    assert "Grouped by config, compact view" in line


@needs_textual
def test_g_toggles_grouping():
    app = tui.make_app(every_case(), group="config", detailed=False)

    async def steps(pilot):
        before = top_labels(app)
        await pilot.press("g")
        after = top_labels(app)
        await pilot.press("g")
        return before, after, top_labels(app)

    before, after, back = run(app, steps)

    assert before[0].startswith("empty_unknown")
    assert [label.split()[0] for label in after][:2] == ["create", "update"]
    assert back == before


@needs_textual
def test_d_toggles_detail():
    app = tui.make_app(every_case(), group="config", detailed=False)

    async def steps(pilot):
        compact = labels(app)
        await pilot.press("d")
        return compact, labels(app), status(app)

    compact, detailed, line = run(app, steps)

    assert not any(" = " in label for label in compact)
    assert any(label.startswith("id = ") for label in detailed)
    assert any("<masked new data>" in label for label in detailed)
    assert "detailed view" in line


@needs_textual
def test_expand_and_collapse_all():
    app = tui.make_app(every_case(), group="config", detailed=True)

    def expanded(node):
        return [n.is_expanded for n in walk(node) if n.allow_expand]

    async def steps(pilot):
        opened = expanded(tree_of(app).root)
        await pilot.press("c")
        closed = expanded(tree_of(app).root)
        root_open = tree_of(app).root.is_expanded
        await pilot.press("e")
        return opened, closed, root_open, expanded(tree_of(app).root)

    opened, closed, root_open, reopened = run(app, steps)

    assert opened and all(opened)
    assert not any(closed)
    assert root_open
    assert all(reopened)


@needs_textual
@pytest.mark.parametrize("keys", [(), ("d",), ("g",), ("g", "d")])
def test_no_canary_in_any_node(keys):
    app = tui.make_app(every_case(), group="config", detailed=False)

    async def steps(pilot):
        await pilot.press(*keys)
        return labels(app), status(app)

    every, line = run(app, steps)

    # A floor, so an empty walk cannot pass.
    assert len(every) > 20
    assert not [label for label in every if CANARY in label]
    assert CANARY not in line


@needs_textual
def test_markup_in_plan_text_renders_literally():
    broken = ConfigPlan(name="[red]broken", failed=True)
    app = tui.make_app([markup_config(), broken], group="config", detailed=True)

    async def steps(pilot):
        return labels(app), status(app), app.export_screenshot()

    every, line, screen = run(app, steps)

    joined = "\n".join(every)
    assert "[bold]cfg  +1" in joined
    assert "[red]mod" in joined
    assert "[/]n" in joined
    assert 'v = "[@click=app.quit]"' in joined
    assert "1 failed ([red]broken)" in line

    # What reaches the screen too, not only the label objects.
    for text in ("[bold]cfg", "[red]mod", "[/]n", "[@click=app.quit]", "[red]broken"):
        assert text in screen


@needs_textual
def test_q_quits():
    app = tui.make_app(every_case(), group="config", detailed=False)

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
    app = tui.make_app(configs, group="action", detailed=False)

    async def steps(pilot):
        return labels(app)

    assert run(app, steps) == [
        "No changes in the configs that planned; 1 failed: broken"
    ]


def find(app, prefix):
    return next(n for n in walk(tree_of(app).root) if n.label.plain.startswith(prefix))


@needs_textual
@pytest.mark.parametrize("keys", [("d",), ("g", "g"), ("d", "g", "g", "d")])
def test_toggles_keep_folds_and_cursor(keys):
    app = tui.make_app(every_case(), group="config", detailed=False)

    async def steps(pilot):
        find(app, "every_action").collapse()
        # The cursor moves by line, so let the fold redraw the lines first.
        await pilot.pause()
        modules = find(app, "modules")
        tree_of(app).move_cursor(modules)
        await pilot.pause()
        assert tree_of(app).cursor_node is modules

        await pilot.press(*keys)
        await pilot.pause()

        return (
            find(app, "every_action").is_expanded,
            find(app, "modules").is_expanded,
            tree_of(app).cursor_node.label.plain,
        )

    folded, other, cursor = run(app, steps)

    assert folded is False
    assert other is True
    assert cursor.startswith("modules")


@needs_textual
def test_long_labels_scroll_horizontally():
    app = tui.make_app(every_case(), group="config", detailed=True)

    async def steps(pilot):
        tree = tree_of(app)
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
