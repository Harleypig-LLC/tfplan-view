import asyncio
import sys
from importlib.util import find_spec
from pathlib import Path

import pytest

from tfplan_view import tui
from tfplan_view.model import Action, Address, Change, ConfigPlan, load_config
from tfplan_view.render_tree import render_tree
from tfplan_view.sources import Source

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
    assert any("(sensitive)" in label for label in labels) == detailed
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


def test_run_interactive_without_textual(monkeypatch):
    # A None entry makes the import raise ImportError, as when not installed.
    for name in ("textual", "textual.app"):
        monkeypatch.setitem(sys.modules, name, None)

    with pytest.raises(tui.TextualMissing) as info:
        tui.run_interactive(every_case(), group="config", detailed=False)

    assert "pip install 'tfplan-view[tui]'" in str(info.value)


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

    # The same top-level lines the text tree prints, failed config included.
    text = render_tree(every_case(), group="config", detailed=False, color=False)
    assert tops == [line for line in text.splitlines()[:-2] if line[:1].isalnum()]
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
    assert any("(sensitive)" in label for label in detailed)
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
