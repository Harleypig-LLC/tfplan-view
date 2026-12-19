import os
import re
import unicodedata
from pathlib import Path

import pytest

from tfplan_view.model import MASKED, Action, Address, Change, ConfigPlan, load_config
from tfplan_view.render_tree import render_tree
from tfplan_view.sources import Source
from tfplan_view.summary import GroupBy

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


# Snapshots are taken at a fixed width, whatever the terminal running them.
WIDTH = 80


def render(
    configs,
    group: GroupBy = "config",
    detailed=False,
    color=False,
    ascii=False,
    width: int | None = WIDTH,
    encoding: str | None = None,
    outputs=True,
):
    return render_tree(
        configs,
        group=group,
        detailed=detailed,
        color=color,
        outputs=outputs,
        ascii=ascii,
        width=width,
        encoding=encoding,
    )


def columns(text: str) -> int:
    """Terminal columns, counted here rather than by the code under test."""
    return sum(
        0
        if unicodedata.combining(c)
        else 2
        if unicodedata.east_asian_width(c) in "WF"
        else 1
        for c in text
    )


def summary_text(output: str) -> str:
    """The summary line, its wrapped lines joined back into one."""
    block = output.rstrip("\n").split("\n\n")[-1]

    return " ".join(line.strip() for line in block.splitlines())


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


# --- output changes are left out of the tree unless asked for (#36) -------

# The snapshots above are rendered with outputs shown, so they are what
# --outputs must reproduce; the tests here cover the default.

# The cases whose plans change an output; the rest must render unchanged.
OUTPUT_CASES = [
    name
    for name in SNAPSHOT_CASES
    if any(c.outputs for c in configs_for(name, "plans"))
]


def outputs_nodes(text: str) -> list[str]:
    """Lines that open an ``output changes`` node, under either set of
    glyphs."""
    return [
        ln for ln in text.splitlines() if re.search(r"(── |-- )output changes$", ln)
    ]


def test_the_cases_that_change_an_output_are_found():
    # Without this the tests below could pass reading nothing.
    assert {"all", "ordinary", "sensitive"} <= set(OUTPUT_CASES)
    assert set(OUTPUT_CASES) < set(SNAPSHOT_CASES)


@pytest.mark.parametrize("detailed", DETAIL, ids=["compact", "detailed"])
@pytest.mark.parametrize("group", GROUPS)
@pytest.mark.parametrize("name", SNAPSHOT_CASES)
def test_the_default_tree_has_no_outputs_node(name, group, detailed):
    hidden = render(configs_for(name, "plans"), group, detailed, outputs=False)
    snapshot = snapshot_path(name, group, detailed).read_text(encoding="utf-8")

    assert outputs_nodes(hidden) == []

    if name in OUTPUT_CASES:
        assert outputs_nodes(snapshot), "the snapshot shows the outputs node"

    else:
        assert hidden == snapshot


def test_render_tree_leaves_outputs_out_unless_asked():
    configs = [load("sensitive")]
    default = render_tree(configs, group="config", detailed=False, color=False)

    assert outputs_nodes(default) == []
    assert outputs_nodes(render(configs, outputs=True))


SENSITIVE_DEFAULT = """\
s  +1 ~3 -1
├── terraform_data.created  (create)
├── terraform_data.destroyed  (delete)
├── terraform_data.in_list  (update)
├── terraform_data.in_map  (update)
└── terraform_data.top  (update)

Summary: 0 failed; 1 with changes (+1 ~3 -1 outputs=1); 0 no change
"""


def test_the_default_tree_of_a_plan_that_changes_an_output():
    plan = load("sensitive").model_copy(update={"name": "s"})

    assert render([plan], outputs=False) == SENSITIVE_DEFAULT


# --- the outputs count follows the outputs it counts (#74) ----------------

OUTPUTS_COUNT = re.compile(r"\boutputs=\d+")


def counted_lines(output: str) -> list[str]:
    """The lines above the summary that carry an ``outputs=N`` count."""
    tree = output.rstrip("\n").rpartition("\n\n")[0]

    return [ln for ln in tree.splitlines() if OUTPUTS_COUNT.search(ln)]


@pytest.mark.parametrize("detailed", DETAIL, ids=["compact", "detailed"])
@pytest.mark.parametrize("group", GROUPS)
@pytest.mark.parametrize("name", OUTPUT_CASES)
def test_only_the_summary_counts_hidden_outputs(name, group, detailed):
    # Red if a config, action or bucket line still counts hidden outputs,
    # or if the summary stops counting them.
    configs = configs_for(name, "plans")
    hidden = render(configs, group, detailed, outputs=False)
    shown = render(configs, group, detailed, outputs=True)

    assert counted_lines(shown), "the shown tree counts the outputs"
    assert counted_lines(hidden) == []
    assert OUTPUTS_COUNT.search(summary_text(hidden))
    assert summary_text(hidden) == summary_text(shown)


@pytest.mark.parametrize("outputs", [False, True], ids=["default", "outputs"])
@pytest.mark.parametrize("detailed", DETAIL, ids=["compact", "detailed"])
@pytest.mark.parametrize("group", GROUPS)
def test_the_outputs_count_follows_the_flag(group, detailed, outputs):
    output = render([load("sensitive")], group, detailed, outputs=outputs)
    # Under action grouping the config appears once per action, and the
    # output's count is on the one under its own action.
    config_lines = [ln for ln in output.splitlines() if "sensitive  " in ln]

    assert any(ln.endswith(" outputs=1") for ln in config_lines) == outputs
    assert "outputs=1)" in summary_text(output)


def only_an_output() -> ConfigPlan:
    plan = load("sensitive").model_copy(update={"name": "s", "changes": ()})

    assert plan.outputs and not plan.changes and not plan.clean

    return plan


@pytest.mark.parametrize("detailed", DETAIL, ids=["compact", "detailed"])
def test_a_plan_changing_only_an_output_reads_as_changed_not_clean(detailed):
    # Red if the line goes bare, or still counts the hidden output.
    output = render([only_an_output()], "config", detailed, outputs=False)

    assert output == (
        "s  output changes only\n"
        "\n"
        "Summary: 0 failed; 1 with changes (outputs=1); 0 no change\n"
    )


@pytest.mark.parametrize("detailed", DETAIL, ids=["compact", "detailed"])
def test_a_plan_changing_only_an_output_under_action_grouping(detailed):
    # Red if the action or the bucket line goes bare, or is dropped.
    output = render([only_an_output()], "action", detailed, outputs=False)

    assert output == (
        "update  output changes only\n"
        "└── s  output changes only\n"
        "\n"
        "Summary: 0 failed; 1 with changes (outputs=1); 0 no change\n"
    )


OUTPUTS_ONLY_HIDDEN = {
    "config": "outputs_only  output changes only\n",
    "action": (
        "create  output changes only\n"
        "└── outputs_only  output changes only\n"
        "update  output changes only\n"
        "└── outputs_only  output changes only\n"
        "delete  output changes only\n"
        "└── outputs_only  output changes only\n"
    ),
}


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("group", GROUPS)
def test_a_real_plan_changing_only_outputs(group, tool):
    # The outputs_only fixture: one output each created, updated and
    # deleted, beside a resource and an output that do not change. Red if
    # an output-only config, action or bucket line counts hidden outputs,
    # goes bare, or is dropped.
    configs = [load("outputs_only", tool)]
    summary = "\nSummary: 0 failed; 1 with changes (outputs=3); 0 no change\n"
    hidden = render(configs, group, outputs=False)
    shown = render(configs, group, outputs=True)

    assert hidden == OUTPUTS_ONLY_HIDDEN[group] + summary
    assert shown.splitlines()[0] == (
        "outputs_only  outputs=3" if group == "config" else "create  outputs=1"
    )
    assert "output changes only" not in shown


@pytest.mark.parametrize("group", GROUPS)
def test_output_changes_only_is_dimmed_as_no_change_is(group):
    # Red if the note takes the counts' plain style.
    output = render([only_an_output()], group, color=True, outputs=False)
    # The config line, or the action line and its bucket line.
    lines = 1 if group == "config" else 2

    assert output.count("\x1b[2moutput changes only\x1b[0m") == lines
    assert output.count("output changes only") == lines


def test_a_line_with_resources_and_outputs_keeps_its_resource_counts():
    # Red if the note replaces counts that are still there to show.
    # The update group holds the output beside three resource updates.
    output = render([named("sensitive", "s")], "action", outputs=False)
    lines = output.splitlines()
    at = lines.index("update  ~3")

    assert "output changes only" not in output
    assert lines[at + 1] == "└── s  ~3"


# --- output changes set apart from the resource changes (#66) --------------


def named(case: str, name: str) -> ConfigPlan:
    return load(case).model_copy(update={"name": name})


def no_output_changes() -> ConfigPlan:
    plan = named("sensitive", "x").model_copy(update={"outputs": ()})

    assert plan.changes and not plan.outputs

    return plan


def module_named_outputs() -> ConfigPlan:
    """``ordinary`` with its module call ``modules`` renamed ``outputs``."""
    plan = named("ordinary", "x")

    def renamed(change: Change) -> Change:
        module = tuple(
            ("outputs" if name == "modules" else name, key)
            for name, key in change.address.module
        )
        address = change.address.model_copy(update={"module": module})

        return change.model_copy(update={"address": address})

    changes = tuple(renamed(c) for c in plan.changes)

    assert any(c.address.module[:1] == (("outputs", "a.example"),) for c in changes)

    return plan.model_copy(update={"changes": changes})


SENSITIVE_OUTPUTS = """\
s  +1 ~3 -1 outputs=1
├── terraform_data.created  (create)
├── terraform_data.destroyed  (delete)
├── terraform_data.in_list  (update)
├── terraform_data.in_map  (update)
├── terraform_data.top  (update)
│
└── output changes
    └── secret_out  (update)

Summary: 0 failed; 1 with changes (+1 ~3 -1 outputs=1); 0 no change
"""

SENSITIVE_OUTPUTS_ASCII = """\
s  +1 ~3 -1 outputs=1
|-- terraform_data.created  (create)
|-- terraform_data.destroyed  (delete)
|-- terraform_data.in_list  (update)
|-- terraform_data.in_map  (update)
|-- terraform_data.top  (update)
|
`-- output changes
    `-- secret_out  (update)

Summary: 0 failed; 1 with changes (+1 ~3 -1 outputs=1); 0 no change
"""


def test_output_changes_are_set_apart_below_the_resources():
    # Red with the old label, or without the spacer line.
    output = render([named("sensitive", "s")])

    assert output == SENSITIVE_OUTPUTS
    assert output.splitlines()[6] == "│"
    assert output.splitlines()[7] == "└── output changes"


def test_output_changes_are_set_apart_in_ascii():
    output = render([named("sensitive", "s")], ascii=True)

    assert output == SENSITIVE_OUTPUTS_ASCII
    assert output.splitlines()[6] == "|"


def test_output_changes_are_set_apart_under_action_grouping():
    # The spacer carries the config level's prefix, so only the inner
    # column shows the gap.
    output = render([named("sensitive", "s"), named("ordinary", "o")], "action")

    assert output == (
        "create  +4 outputs=2\n"
        "├── s  +1\n"
        "│   └── terraform_data.created\n"
        "└── o  +3 outputs=2\n"
        "    ├── modules\n"
        "    │   ├── a.example\n"
        "    │   └── b.example\n"
        "    ├── terraform_data.copy\n"
        "    │\n"
        "    └── output changes\n"
        "        ├── hosts\n"
        "        └── modules\n"
        "update  ~3 outputs=1\n"
        "└── s  ~3 outputs=1\n"
        "    ├── terraform_data.in_list\n"
        "    ├── terraform_data.in_map\n"
        "    ├── terraform_data.top\n"
        "    │\n"
        "    └── output changes\n"
        "        └── secret_out\n"
        "delete  -1\n"
        "└── s  -1\n"
        "    └── terraform_data.destroyed\n"
        "\n"
        "Summary: 0 failed; 2 with changes (+4 ~3 -1 outputs=3); 0 no change\n"
    )


def is_spacer(line: str) -> bool:
    """A line of connectors alone, under either set of glyphs."""
    return bool(line.strip()) and not line.strip(" │|")


@pytest.mark.parametrize("group", GROUPS)
def test_output_changes_alone_get_no_spacer(group):
    # Red if the spacer is drawn with nothing above it to set apart.
    output = render([only_an_output()], group)
    lines = output.splitlines()

    assert not [line for line in lines if is_spacer(line)]

    if group == "config":
        assert output == (
            "s  outputs=1\n"
            "└── output changes\n"
            "    └── secret_out  (update)\n"
            "\n"
            "Summary: 0 failed; 1 with changes (outputs=1); 0 no change\n"
        )

    else:
        assert lines[:3] == [
            "update  outputs=1",
            "└── s  outputs=1",
            "    └── output changes",
        ]


def test_a_module_called_outputs_is_not_the_output_changes():
    # Red if the branch is still labelled as a module call can be.
    output = render([module_named_outputs()])

    assert output == (
        "x  +3 outputs=2\n"
        "├── outputs\n"
        "│   ├── a.example  (create)\n"
        "│   └── b.example  (create)\n"
        "├── terraform_data.copy  (create)\n"
        "│\n"
        "└── output changes\n"
        "    ├── hosts  (create)\n"
        "    └── modules  (create)\n"
        "\n"
        "Summary: 0 failed; 1 with changes (+3 outputs=2); 0 no change\n"
    )


def key_named_output_changes() -> ConfigPlan:
    """``ordinary`` with its module key ``a.example`` renamed ``output
    changes``, the outputs branch's own label."""
    plan = named("ordinary", "o")

    def renamed(change: Change) -> Change:
        module = tuple(
            (name, "output changes" if key == "a.example" else key)
            for name, key in change.address.module
        )
        address = change.address.model_copy(update={"module": module})

        return change.model_copy(update={"address": address})

    return plan.model_copy(update={"changes": tuple(map(renamed, plan.changes))})


KEY_NAMED_OUTPUT_CHANGES = {
    "config": (
        "o  +3 outputs=2\n"
        "├── modules\n"
        "│   ├── b.example  (create)\n"
        "│   └── output changes  (create)\n"
        "├── terraform_data.copy  (create)\n"
        "│\n"
        "└── output changes\n"
        "    ├── hosts  (create)\n"
        "    └── modules  (create)\n"
    ),
    "action": (
        "create  +3 outputs=2\n"
        "└── o  +3 outputs=2\n"
        "    ├── modules\n"
        "    │   ├── b.example\n"
        "    │   └── output changes\n"
        "    ├── terraform_data.copy\n"
        "    │\n"
        "    └── output changes\n"
        "        ├── hosts\n"
        "        └── modules\n"
    ),
}


@pytest.mark.parametrize("group", GROUPS)
def test_a_key_labelled_output_changes_is_not_the_outputs_branch(group):
    # The branch is known by where it came from: red if it is found by its
    # label, which spaces and dims the key as well.
    output = render([key_named_output_changes()], group)

    assert output.split("\n\n")[0] + "\n" == KEY_NAMED_OUTPUT_CHANGES[group]


def test_a_key_labelled_output_changes_is_not_dimmed():
    lines = render([key_named_output_changes()], color=True).splitlines()
    key = lines.index("│   └── output changes  (\x1b[32mcreate\x1b[0m)")

    assert lines[key - 1] == "│   ├── b.example  (\x1b[32mcreate\x1b[0m)"
    branch = lines.index("└── \x1b[2moutput changes\x1b[0m")

    assert lines[branch - 1] == "│"
    assert sum("\x1b[2m" in line for line in lines) == 1


@pytest.mark.parametrize("detailed", DETAIL, ids=["compact", "detailed"])
@pytest.mark.parametrize("group", GROUPS)
def test_no_output_changes_draw_no_spacer_and_no_branch(group, detailed):
    plan = no_output_changes()
    shown = render([plan], group, detailed, outputs=True)

    assert shown == render([plan], group, detailed, outputs=False)

    if group == "config" and not detailed:
        assert shown == (
            "x  +1 ~3 -1\n"
            "├── terraform_data.created  (create)\n"
            "├── terraform_data.destroyed  (delete)\n"
            "├── terraform_data.in_list  (update)\n"
            "├── terraform_data.in_map  (update)\n"
            "└── terraform_data.top  (update)\n"
            "\n"
            "Summary: 0 failed; 1 with changes (+1 ~3 -1); 0 no change\n"
        )


def test_the_spacer_follows_the_whole_last_resource_in_the_detailed_view():
    tree = render([named("sensitive", "s")], detailed=True).split("\n\n")[0]

    assert tree.splitlines()[-6:] == [
        "├── terraform_data.top  (update)",
        "│   ├── input = <masked old data> → <masked new data>",
        "│   └── output = <masked old data> → (known after apply)",
        "│",
        "└── output changes",
        "    └── secret_out = <masked old data> → <masked new data>  (update)",
    ]


def test_the_spacer_and_label_never_wrap_at_a_narrow_width():
    output = render([named("sensitive", "s")], "action", width=30)
    lines = output.split("\n\n")[0].splitlines()
    update = lines[lines.index("update  ~3 outputs=1") :][:7]

    assert update == [
        "update  ~3 outputs=1",
        "└── s  ~3 outputs=1",
        "    ├── terraform_data.in_list",
        "    ├── terraform_data.in_map",
        "    ├── terraform_data.top",
        "    │",
        "    └── output changes",
    ]
    assert lines[lines.index("    └── output changes") + 1] == "        └── secret_out"
    # Elsewhere a resource's label is longer than the room, and stays whole.
    assert max(columns(line) for line in update) <= 30


def test_the_output_changes_label_is_dim_and_the_spacer_plain():
    lines = render([named("sensitive", "s")], color=True).splitlines()
    spacer = next(i for i, line in enumerate(lines) if is_spacer(line))

    assert lines[spacer] == "│"
    assert lines[spacer + 1] == "└── \x1b[2moutput changes\x1b[0m"
    assert "\x1b[33mupdate\x1b[0m" in lines[spacer + 2]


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

    # A create shows a masked list element as the new side's marker; an
    # update shows a value masked on both sides as old marker → new,
    # whether the mask is the whole attribute or a value inside it.
    assert "│               └── <masked new data>\n" in output
    assert "input = <masked old data> → <masked new data>" in output
    assert "secret = <masked old data> → <masked new data>" in output


# --- the empty-value filter, on the real fixture --------------------------


@pytest.mark.parametrize("tool", TOOLS)
def test_detailed_view_shows_no_empty_or_unknown_value(tool):
    output = render([load("empty_unknown", tool)], detailed=True)
    created = output.split("terraform_data.created", 1)[1].split("\n├── ", 1)[0]
    lines = created.splitlines()

    # Positive control: the known value is there, under the create.
    assert any("known = visible" in line for line in lines)

    for line in lines:
        assert not line.endswith(("= ''", '= ""', "= ", "= []", "= {}", "= null"))
        assert "known after apply" not in line

    names = [line.split("── ", 1)[-1].split(" = ")[0] for line in lines]

    for absent in ("empty_string", "empty_list", "empty_map", "unknown", "store"):
        assert absent not in names


# --- the summary: failed and clean configs ---------------------------------


@pytest.mark.parametrize("group", GROUPS)
def test_summary_names_the_failed_and_the_clean_config(group):
    last = summary_text(render(every_case("plans"), group))

    assert last.startswith("Summary: 1 failed (broken);")
    assert last.endswith("; 1 no change (no_changes)")


def test_a_failed_config_is_marked_in_the_tree():
    output = render(every_case("plans"))

    assert "broken  FAILED: did not plan" in output.splitlines()
    assert "no_changes  no change" in output.splitlines()


def test_only_a_failed_config_renders_the_failure_not_an_empty_tree():
    output = render([ConfigPlan(name="broken", failed=True)], group="action")

    assert output == "Summary: 1 failed (broken); 0 with changes; 0 no change\n"


def test_configs_with_changes_come_first_then_the_rest_by_name():
    # Requirement 6 of #43, shared with the interface through tree_order.
    # Breaks if the tree keeps the order given.
    configs = [
        ConfigPlan(name="quiet", failed=False),
        ConfigPlan(name="b_broken", failed=True),
        load("modules"),
        load("labels"),
        ConfigPlan(name="A", failed=False),
    ]
    tops = [line for line in render(configs).splitlines() if line and line[0].isalpha()]

    assert tops[:2] == ["modules  +5 ~1 -1", "labels  +1 ~3"]
    assert tops[2:5] == [
        "A  no change",
        "b_broken  FAILED: did not plan",
        "quiet  no change",
    ]


@pytest.mark.parametrize("group", GROUPS)
@pytest.mark.parametrize("detailed", DETAIL)
def test_no_output_says_clean(group, detailed):
    # Requirement 3 of #43: the state word is "no change" everywhere.
    output = render(every_case("plans"), group, detailed)

    assert "no change" in output
    assert not re.search(r"\bclean\b", output)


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

    assert "|-- hosts" in output
    assert "`-- terraform_data.worker  (delete)" in output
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
            line.startswith(("c\\n", "└──", "    ", "Summary")) or not line
            for line in output.splitlines()
        )


# --- wrapping long brackets ------------------------------------------------


@pytest.mark.parametrize("width", [40, 60, 80, 120])
@pytest.mark.parametrize("ascii", [False, True], ids=["unicode", "ascii"])
def test_tags_wrap_to_the_width(width, ascii):
    output = render(every_case("plans"), width=width, ascii=ascii)

    # A piece longer than the room left stays whole, so check only lines
    # that can break: those whose tag holds a separator. The summary line
    # included: it wraps after a ";" like a tag.
    wrapped = 0

    for line in output.splitlines():
        tag = line.split("  (", 1)[-1] if "  (" in line else line
        wrapped += line.rstrip().endswith(",")

        if columns(line) > width:
            assert not any(sep in tag for sep in ("; ", ", ")), line

    # Positive control: at 40 columns the move's tag does wrap.
    assert wrapped or width > 40


def test_a_wrapped_tag_continues_under_its_opening_parenthesis():
    lines = render([load("every_action")], width=40).splitlines()
    head = next(i for i, line in enumerate(lines) if line.endswith("(move,"))
    column = lines[head].index("(") + 1

    assert lines[head + 1].startswith("│")
    assert lines[head + 1][column - 1] == " "
    assert lines[head + 1][column:] == "from terraform_data.renamed_old)"


def test_wrapping_counts_visible_columns_not_colour_codes():
    plain = render(every_case("plans"), width=60)
    coloured = render(every_case("plans"), width=60, color=True)

    stripped = re.sub(r"\x1b\[[0-9;]*m", "", coloured)

    assert stripped == plain


def test_wrapping_loses_and_reorders_nothing():
    wide = render(every_case("plans"), width=10_000)
    narrow = render(every_case("plans"), width=30)

    def words(text):
        return re.sub(r"[│|]", " ", text).split()

    assert words(narrow) == words(wide)


# --- the detailed view shows a plan string spelling a marker apart from a mask


def _detailed_after(after, after_unknown=None):
    item = Change(
        config="c",
        action=Action.CREATE,
        actions=("create",),
        address=Address(
            module=(), mode="managed", type="t", name="n", index=None, full="t.n"
        ),
        changed=(),
        after=after,
        after_unknown=after_unknown if after_unknown is not None else {},
    )

    return render([ConfigPlan(name="c", failed=False, changes=(item,))], detailed=True)


def test_a_plan_string_spelling_sensitive_is_quoted_not_bare():
    output = _detailed_after({"real": "<masked new data>", "masked": MASKED})

    assert 'real = "<masked new data>"' in output
    assert "masked = <masked new data>" in output


@pytest.mark.parametrize(
    "key", ["k\x9b[2J", "k‮", "k\nforged", "k\x1b]0;t\x07", "k\U000e0041"]
)
def test_a_hostile_map_key_cannot_reach_the_terminal(key):
    output = _detailed_after({"m": {key: "v"}})

    assert not any(unicodedata.category(c) in {"Cc", "Cf"} for c in output if c != "\n")
    assert len(output.splitlines()) == 6


# --- wide characters, and what the stream cannot encode --------------------


def _named(*names: str, config: str = "c") -> ConfigPlan:
    changes = tuple(
        Change(
            config=config,
            action=Action.CREATE,
            actions=("create",),
            address=Address(
                module=(),
                mode="managed",
                type="t",
                name=name,
                index=None,
                full=f"t.{name}",
            ),
            changed=(),
            after={},
            after_unknown={},
        )
        for name in names
    )

    return ConfigPlan(name=config, failed=False, changes=changes)


def _other(*actions: str, config: str = "c") -> ConfigPlan:
    change = Change(
        config=config,
        action=Action.OTHER,
        actions=actions,
        address=Address(
            module=(), mode="managed", type="t", name="n", index=None, full="t.n"
        ),
        changed=(),
        after={},
        after_unknown={},
    )

    return ConfigPlan(name=config, failed=False, changes=(change,))


def test_wrapping_counts_a_wide_character_as_two_columns():
    # Six wide action names: by len() the tag fits 40, by columns it does not.
    config = _other(*(f"日本{i:02}" for i in range(6)))
    lines = render([config], width=40).splitlines()

    tag = [line for line in lines if "日本" in line]
    assert len(tag) > 1
    assert all(columns(line) <= 40 for line in tag)


@pytest.mark.parametrize("encoding", ["ascii", "cp1252"])
def test_unencodable_text_is_escaped_before_it_is_wrapped(encoding):
    config = _other(*(f"日本é{i:02}" for i in range(8)), config="é日本")
    # ASCII glyphs, as the CLI chooses for a stream that cannot draw boxes.
    output = render([config], width=40, ascii=True, encoding=encoding)

    # Encodes as it is: nothing is left for the writer to escape.
    output.encode(encoding)

    assert "\\u65e5\\u672c" in output
    assert ("é" in output) == (encoding == "cp1252")

    for line in output.splitlines():
        if columns(line) > 40:
            assert not any(sep in line.split("  (", 1)[-1] for sep in ("; ", ", "))
