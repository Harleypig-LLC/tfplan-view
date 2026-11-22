import os
from pathlib import Path

import pytest

from tfplan_view.model import Action, Address, Change, ConfigPlan, load_config
from tfplan_view.render_tree import render_tree
from tfplan_view.sources import Source

FIXTURES = Path(__file__).parent / "fixtures"
SNAPSHOTS = Path(__file__).parent / "snapshots"
TOOLS = ("plans", "plans-tofu")
CASES = sorted(p.stem for p in (FIXTURES / "plans").glob("*.json"))
CANARY = "SENSITIVE-CANARY"

# Set to rewrite the snapshots from the Terraform plans; see
# tests/snapshots/README.md.
UPDATE = bool(os.environ.get("UPDATE_SNAPSHOTS"))

GROUPS = ("config", "action")
DETAIL = (False, True)


def load(case: str, tool: str = "plans") -> ConfigPlan:
    return load_config(Source(case, FIXTURES / tool / f"{case}.json"))


def every_case(tool: str) -> list[ConfigPlan]:
    """Every fixture as one combined run, plus a config that failed."""
    return [load(case, tool) for case in CASES] + [
        ConfigPlan(name="broken", failed=True)
    ]


def configs_for(name: str, tool: str) -> list[ConfigPlan]:
    return every_case(tool) if name == "all" else [load(name, tool)]


def render(configs, group="config", detailed=False, color=False, ascii=False):
    return render_tree(
        configs, group=group, detailed=detailed, color=color, ascii=ascii
    )


def snapshot_path(name: str, group: str, detailed: bool) -> Path:
    return SNAPSHOTS / f"{name}.{group}{'.detailed' if detailed else ''}.txt"


SNAPSHOT_CASES = [*CASES, "all"]


# --- snapshots, and Terraform and OpenTofu render identically (#7) --------


@pytest.mark.parametrize("detailed", DETAIL, ids=["compact", "detailed"])
@pytest.mark.parametrize("group", GROUPS)
@pytest.mark.parametrize("name", SNAPSHOT_CASES)
def test_snapshot(name, group, detailed):
    path = snapshot_path(name, group, detailed)
    output = render(configs_for(name, "plans"), group, detailed)

    if UPDATE:
        SNAPSHOTS.mkdir(exist_ok=True)
        path.write_text(output, encoding="utf-8")

    assert output == path.read_text(encoding="utf-8")


@pytest.mark.parametrize("detailed", DETAIL, ids=["compact", "detailed"])
@pytest.mark.parametrize("group", GROUPS)
@pytest.mark.parametrize("name", SNAPSHOT_CASES)
def test_opentofu_renders_identically_to_terraform(name, group, detailed):
    terraform = render(configs_for(name, "plans"), group, detailed)
    tofu = render(configs_for(name, "plans-tofu"), group, detailed)

    assert tofu == terraform


def test_every_snapshot_is_one_this_suite_writes():
    expected = {
        snapshot_path(name, group, detailed).name
        for name in SNAPSHOT_CASES
        for group in GROUPS
        for detailed in DETAIL
    }

    assert {p.name for p in SNAPSHOTS.glob("*.txt")} == expected


# --- secrets ---------------------------------------------------------------


@pytest.mark.parametrize("color", [False, True], ids=["plain", "color"])
@pytest.mark.parametrize("detailed", DETAIL, ids=["compact", "detailed"])
@pytest.mark.parametrize("group", GROUPS)
@pytest.mark.parametrize("tool", TOOLS)
def test_no_canary_in_any_rendered_output(tool, group, detailed, color):
    # Positive control: the plans really carry them.
    assert CANARY in (FIXTURES / tool / "sensitive.json").read_text(encoding="utf-8")

    output = render(every_case(tool), group, detailed, color)

    assert CANARY not in output


def test_masked_values_show_as_sensitive_in_the_detailed_view():
    output = render([load("sensitive")], detailed=True)

    assert "input.secret = (sensitive)" in output
    assert "input[0].token = (sensitive)" in output
    assert 'input[1].token = "visible-list-value"' in output


# --- the empty-value filter, on the real fixture --------------------------


@pytest.mark.parametrize("tool", TOOLS)
def test_detailed_view_shows_no_empty_or_unknown_value(tool):
    output = render([load("empty_unknown", tool)], detailed=True)
    values = [line for line in output.splitlines() if " = " in line]

    # Positive control: the known values are there.
    assert any('input.known = "visible"' in line for line in values)

    for line in values:
        assert not line.endswith(("= ''", '= ""', "= []", "= {}", "= null"))

    paths = [line.split(" = ")[0] for line in values]

    for absent in ("empty_string", "empty_list", "empty_map", "unknown", "store"):
        assert not any(absent in path for path in paths)


# --- the summary: failed and clean configs ---------------------------------


@pytest.mark.parametrize("group", GROUPS)
def test_summary_names_the_failed_and_the_clean_config(group):
    last = render(every_case("plans"), group).splitlines()[-1]

    assert last.startswith("Summary: 1 failed (broken);")
    assert last.endswith("; 1 clean (no_changes)")


def test_a_failed_config_is_marked_in_the_tree():
    output = render(every_case("plans"))

    assert "broken  FAILED: did not plan" in output.splitlines()
    assert "no_changes  clean" in output.splitlines()


def test_only_a_failed_config_renders_the_failure_not_an_empty_tree():
    output = render([ConfigPlan(name="broken", failed=True)], group="action")

    assert output == "Summary: 1 failed (broken); 0 with changes; 0 clean\n"


# --- colour and glyphs -----------------------------------------------------


def test_no_escape_sequence_without_color():
    assert "\x1b" not in render(every_case("plans"), detailed=True)


def test_color_colours_actions_counts_and_failure():
    output = render(every_case("plans"), color=True)

    assert "\x1b[32mcreate\x1b[0m" in output
    assert "\x1b[32m+1\x1b[0m" in output
    assert "\x1b[1;31m1 failed (broken)\x1b[0m" in output


def test_color_changes_nothing_but_the_escapes():
    plain = render(every_case("plans"), detailed=True)
    coloured = render(every_case("plans"), detailed=True, color=True)

    stripped = coloured
    for code in ("1", "2", "1;31", "31", "32", "33", "34", "35", "36", "37"):
        stripped = stripped.replace(f"\x1b[{code}m", "")

    assert stripped.replace("\x1b[0m", "") == plain


def test_ascii_glyphs():
    output = render([load("modules")], ascii=True)

    assert "|-- create" in output
    assert "`-- delete  [worker[2]]" in output
    assert not any(ord(char) > 127 for char in output)


# --- plan text cannot forge lines or drive the terminal --------------------


def test_control_characters_in_plan_text_are_escaped():
    hostile = Change(
        config="c",
        action=Action.UPDATE,
        actions=("update",),
        address=Address(
            module=(("m\n└── fake", "k\x1b[2J"),),
            mode="managed",
            type="t",
            name="n\nforged",
            index=None,
            full="x",
        ),
        changed=("attr\x9b",),
        after={"v": "a\x1b]0;title\x07"},
        after_unknown={},
    )
    config = ConfigPlan(name="c\n", failed=False, changes=(hostile,))

    for detailed in DETAIL:
        output = render([config], detailed=detailed)

        assert "\x1b" not in output
        assert "\x9b" not in output
        assert "\x07" not in output
        assert all(
            line.startswith(("c\\x0a", "└──", "    ", "Summary")) or not line
            for line in output.splitlines()
        )
