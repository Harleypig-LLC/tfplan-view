import re
import unicodedata

import pytest

from tests.test_render_tree import (
    CANARY,
    DETAIL,
    FIXTURES,
    GROUPS,
    SNAPSHOT_CASES,
    SNAPSHOTS,
    TOOLS,
    UPDATE,
    columns,
    configs_for,
    every_case,
    load,
    summary_text,
)
from tfplan_view.model import MASKED, Action, Address, Change, ConfigPlan
from tfplan_view.render_table import UNICODE_TABLE_GLYPHS, _pieces, render_table
from tfplan_view.render_tree import render_tree
from tfplan_view.summary import ACTION_ORDER, GroupBy, printable, tree_order

TABLE_SNAPSHOTS = SNAPSHOTS / "table"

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
):
    return render_table(
        configs,
        group=group,
        detailed=detailed,
        color=color,
        ascii=ascii,
        width=width,
        encoding=encoding,
    )


def table_lines(output):
    """The table's own lines: everything before the blank and the summary."""
    lines = output.splitlines()

    return lines[: lines.index("")] if "" in lines else []


def snapshot_path(name, group, detailed):
    return TABLE_SNAPSHOTS / f"{name}.{group}{'.detailed' if detailed else ''}.txt"


# --- snapshots, and Terraform and OpenTofu render identically -------------


@pytest.mark.parametrize("detailed", DETAIL, ids=["compact", "detailed"])
@pytest.mark.parametrize("group", GROUPS)
@pytest.mark.parametrize("name", SNAPSHOT_CASES)
def test_snapshot(name, group, detailed):
    path = snapshot_path(name, group, detailed)
    output = render(configs_for(name, "plans"), group, detailed)

    if UPDATE:
        TABLE_SNAPSHOTS.mkdir(exist_ok=True)
        path.write_text(output, encoding="utf-8")

    assert output == path.read_text(encoding="utf-8")


@pytest.mark.parametrize("detailed", DETAIL, ids=["compact", "detailed"])
@pytest.mark.parametrize("group", GROUPS)
@pytest.mark.parametrize("name", SNAPSHOT_CASES)
def test_opentofu_renders_identically_to_terraform(name, group, detailed):
    terraform = render(configs_for(name, "plans"), group, detailed)
    tofu = render(configs_for(name, "plans-tofu"), group, detailed)

    assert tofu == terraform


def test_every_table_snapshot_is_one_this_suite_writes():
    expected = {
        snapshot_path(name, group, detailed).name
        for name in SNAPSHOT_CASES
        for group in GROUPS
        for detailed in DETAIL
    }

    assert {p.name for p in TABLE_SNAPSHOTS.glob("*.txt")} == expected


# --- the summary line is the tree's ---------------------------------------


@pytest.mark.parametrize("detailed", DETAIL, ids=["compact", "detailed"])
@pytest.mark.parametrize("group", GROUPS)
@pytest.mark.parametrize("name", SNAPSHOT_CASES)
def test_summary_line_is_the_trees(name, group, detailed):
    configs = configs_for(name, "plans")
    tree = render_tree(configs, group=group, detailed=detailed, color=True)
    table = render(configs, group, detailed, color=True)

    # Both wrap it the same way, at the same width.
    assert table.split("\n\n")[-1] == tree.split("\n\n")[-1]


def test_only_a_failed_config_renders_no_table():
    output = render([ConfigPlan(name="broken", failed=True)], group="action")

    assert output == "Summary: 1 failed (broken); 0 with changes; 0 no change\n"


def test_failed_and_clean_configs_are_rows_by_config():
    rows = [line.split("│")[1:3] for line in table_lines(render(every_case("plans")))]
    cells = [[cell.strip() for cell in row] for row in rows if len(row) == 2]

    assert ["broken", "FAILED"] in cells
    assert ["no_changes", "no change"] in cells


# --- sort order ------------------------------------------------------------


def _column(output, index):
    return [
        line.split("│")[index].strip()
        for line in table_lines(output)[3:-1]
        if line.split("│")[1].strip()
    ]


def test_by_config_rows_run_config_then_action_then_address():
    output = render(every_case("plans"), width=None)
    configs, actions = _column(output, 1), _column(output, 2)

    names = [c.name for c in tree_order(every_case("plans"))]
    assert configs == sorted(configs, key=names.index)

    order = [a.value for a in ACTION_ORDER]
    for config in set(configs):
        mine = [a for c, a in zip(configs, actions, strict=True) if c == config]
        known = [a for a in mine if a in order]
        assert known == sorted(known, key=order.index)


def test_by_action_rows_run_action_then_config():
    output = render(every_case("plans"), "action", width=None)

    actions = _column(output, 2)
    assert actions[0] == "create"
    assert actions.index("update") > actions.index("create")
    assert actions.index("forget") > actions.index("import")


def test_rows_in_one_config_and_action_sort_by_address():
    output = render([load("modules")], width=None)
    created = [
        address
        for action, address in zip(_column(output, 2), _column(output, 4), strict=True)
        if action == "create"
    ]

    assert created == [
        'module.hosts["b.example"].terraform_data.boot_disk',
        'module.hosts["b.example"].terraform_data.firewall',
        'module.hosts["b.example"].terraform_data.instance',
        'module.hosts["b.example"].module.disks.terraform_data.disk[0]',
        'module.hosts["b.example"].module.disks.terraform_data.disk[1]',
    ]


# --- flags -----------------------------------------------------------------


def test_flags_are_visible():
    output = render(every_case("plans"), width=None)

    for flag in ("(-/+)", "(+/-)", "(-/+, importing)", "(from terraform_data."):
        assert flag in output


# --- secrets ---------------------------------------------------------------


@pytest.mark.parametrize("color", [False, True], ids=["plain", "color"])
@pytest.mark.parametrize("detailed", DETAIL, ids=["compact", "detailed"])
@pytest.mark.parametrize("group", GROUPS)
@pytest.mark.parametrize("tool", TOOLS)
def test_no_canary_in_any_rendered_output(tool, group, detailed, color):
    # Positive control: the plans really carry them.
    assert CANARY in (FIXTURES / tool / "sensitive.json").read_text(encoding="utf-8")

    for width in (WIDTH, None):
        output = render(every_case(tool), group, detailed, color, width=width)

        assert CANARY not in output


def test_masks_are_bare_and_a_plan_string_spelling_one_is_quoted():
    output = _detailed_after({"real": "<masked new data>", "masked": MASKED})

    assert '  real = "<masked new data>"' in output
    assert "  masked = <masked new data>" in output


@pytest.mark.parametrize("tool", TOOLS)
def test_detailed_view_shows_no_empty_or_unknown_value(tool):
    output = render([load("empty_unknown", tool)], detailed=True, width=None)
    values = [line.strip("│ ") for line in output.splitlines() if " = " in line]

    # Positive control: the known values are there.
    assert 'input.known = "visible"' in values

    for line in values:
        assert not line.endswith(("= ''", '= ""', "= []", "= {}", "= null"))

    paths = [line.split(" = ")[0] for line in values]

    for absent in ("empty_string", "empty_list", "empty_map", "unknown", "store"):
        assert not any(absent in path for path in paths)


# --- plan text cannot forge lines or drive the terminal --------------------


def _change(**fields):
    defaults = {
        "config": "c",
        "action": Action.CREATE,
        "actions": ("create",),
        "address": Address(
            module=(), mode="managed", type="t", name="n", index=None, full="t.n"
        ),
        "changed": (),
        "after": {},
        "after_unknown": {},
    }

    return Change(**(defaults | fields))


def _detailed_after(after):
    item = _change(after=after)

    return render([ConfigPlan(name="c", failed=False, changes=(item,))], detailed=True)


def test_the_table_keeps_quoting_values_the_tree_shows_bare():
    # Red if the table takes the tree's bare rule (#40): the table is the
    # precise, grep-able view, where "300" and 300 must differ.
    after = {"device_name": "sda", "size": "300"}
    item = _change(after=after)
    config = ConfigPlan(name="c", failed=False, changes=(item,))
    table = render([config], detailed=True)
    tree = render_tree([config], group="config", detailed=True, color=False)

    assert 'device_name = "sda"' in table
    assert 'size = "300"' in table
    assert "device_name = sda" in tree
    assert "size = 300" in tree


HOSTILE = ["k\x9b[2J", "k‮", "k\nforged", "k\x1b]0;t\x07", "k\U000e0041"]


@pytest.mark.parametrize("detailed", DETAIL, ids=["compact", "detailed"])
@pytest.mark.parametrize("text", HOSTILE)
def test_hostile_plan_text_is_escaped(text, detailed):
    item = _change(
        action=Action.UPDATE,
        actions=("update",),
        address=Address(
            module=((text, text),),
            mode="managed",
            type=text,
            name=text,
            index=text,
            full=text,
        ),
        changed=(text,),
        after={text: text},
    )
    output = render(
        [ConfigPlan(name=text, failed=False, changes=(item,))], detailed=detailed
    )

    assert not any(unicodedata.category(c) in {"Cc", "Cf"} for c in output if c != "\n")

    # Every line is a border, a row or the summary: none was forged.
    for line in output.splitlines():
        assert not line or line[0] in "┌├└│" or line.startswith("Summary: ")


# --- borders and glyphs ----------------------------------------------------


@pytest.mark.parametrize("detailed", DETAIL, ids=["compact", "detailed"])
@pytest.mark.parametrize("ascii", [False, True], ids=["unicode", "ascii"])
@pytest.mark.parametrize("width", [70, 80, 120, None])
def test_the_table_is_a_rectangle_within_the_width(width, ascii, detailed):
    lines = table_lines(
        render(every_case("plans"), detailed=detailed, ascii=ascii, width=width)
    )

    assert len({len(line) for line in lines}) == 1

    if width is not None:
        assert len(lines[0]) <= width


def test_ascii_glyphs():
    output = render(every_case("plans"), detailed=True, ascii=True)

    assert output.startswith("+-")
    # The CONFIG column is as wide as the longest config name.
    assert re.search(r"\| empty_unknown +\| create", output)
    assert not any(ord(char) > 127 for char in output)


def test_the_unicode_table_draws_only_the_glyphs_cli_checks():
    output = render(every_case("plans"), detailed=True)
    drawn = {c for line in table_lines(output) for c in line if ord(c) > 127}

    # Positive control: the table really is drawn in box glyphs.
    assert "┼" in drawn
    assert drawn <= set(UNICODE_TABLE_GLYPHS)


def test_rules_meet_value_lines_without_a_junction():
    lines = table_lines(render([load("every_action")], detailed=True))
    value = next(i for i, line in enumerate(lines) if " = " in line)
    rule = next(i for i in range(value, len(lines)) if lines[i].startswith("├"))

    # Under a value line a rule opens columns down, never up.
    assert "┼" not in lines[rule]
    assert "┬" in lines[rule]


# --- colour ----------------------------------------------------------------


def test_no_escape_sequence_without_color():
    assert "\x1b" not in render(every_case("plans"), detailed=True)


def test_color_colours_actions_and_failure():
    output = render(every_case("plans"), color=True)

    assert "\x1b[32mcreate\x1b[0m" in output
    assert "\x1b[1;31mFAILED\x1b[0m" in output
    assert "\x1b[1;31m1 failed (broken)\x1b[0m" in output


def test_color_changes_nothing_but_the_escapes():
    plain = render(every_case("plans"), detailed=True)
    coloured = render(every_case("plans"), detailed=True, color=True)

    assert re.sub(r"\x1b\[[0-9;]*m", "", coloured) == plain


# --- wrapping, and the one-line-per-row form ------------------------------


def _words(output):
    return re.sub(r"[│|+─┌┐└┘├┤┬┴┼-]", " ", output).split()


def test_wrapping_loses_nothing():
    wide = render(every_case("plans"), width=None)
    narrow = render(every_case("plans"), width=70)

    # Cells wrap onto continuation lines, so compare the text, not lines.
    assert "".join(_words(narrow)) != "".join(_words(wide))
    assert sorted("".join(_words(narrow))) == sorted("".join(_words(wide)))


@pytest.mark.parametrize("group", GROUPS)
def test_without_a_width_every_change_is_one_line(group):
    configs = every_case("plans")
    lines = table_lines(render(configs, group, width=None))
    body = lines[3:-1]

    changes = sum(len(c.changes) + len(c.outputs) for c in configs)
    statuses = sum(c.failed or c.clean for c in configs) if group == "config" else 0

    assert len(body) == changes + statuses

    for config in configs:
        for item in config.changes:
            assert sum(item.address.full in line for line in body) >= 1


def test_a_cell_breaks_at_a_space_or_dot_before_it_cuts_a_word():
    # Named short, so 80 columns leave room for every word whole.
    config = load("every_action").model_copy(update={"name": "m"})
    lines = table_lines(render([config], width=80))
    detail = [line.split("│")[5].strip() for line in lines[3:-1]]

    assert "content_base64sha256," in detail
    assert all(len(cell) <= 30 for cell in detail)


@pytest.mark.parametrize("width", [70, 80, 100])
def test_a_dot_inside_an_index_never_ends_a_line(width):
    lines = table_lines(render(every_case("plans"), width=width))
    cells = [line.split("│")[4] for line in lines[3:-1]]
    addresses = [cell.strip() for cell in cells]
    # A piece wider than the column has no break in it and is cut where the
    # column ends, which may fall after a dot; that is not a break there.
    # Each cell is padded by one space on either side.
    broken = [
        a for a, cell in zip(addresses, cells, strict=True) if len(a) < len(cell) - 2
    ]

    # Positive control: at these widths some address does wrap.
    assert "module." in addresses or any(a.endswith("].") for a in addresses)
    assert not any(a.endswith(('["b.', '["a.')) for a in broken)


@pytest.mark.parametrize("group", ["config", "action"])
def test_the_table_says_no_change_not_clean(group):
    # Requirement 3 of #43.
    output = render(every_case("plans"), group=group, width=None)

    assert "no change" in output
    assert not re.search(r"\bclean\b", output)


def test_the_table_lists_configs_as_the_tree_does():
    # #54: changes first in the order given, then the failed and no-change
    # configs by name, in the rows and the summary line alike. Breaks if
    # the table keeps the order given.
    configs = [
        ConfigPlan(name="z", failed=False),
        load("modules"),
        ConfigPlan(name="b_broken", failed=True),
        ConfigPlan(name="a", failed=False),
        load("labels"),
    ]
    output = render(configs, width=None)
    rows = [line.split("│") for line in table_lines(output)]
    cells = [row[1].strip() for row in rows if len(row) > 2 and row[1].strip()]
    names = list(dict.fromkeys(cells[1:]))

    assert names == ["modules", "labels", "a", "b_broken", "z"]
    assert summary_text(output).endswith("; 2 no change (a, z)")


# --- terminal columns, and what the stream cannot encode -------------------


def _one(address: str, *, config="c", changed=(), flags=None) -> ConfigPlan:
    item = _change(
        action=Action.REPLACE if flags else Action.CREATE,
        actions=("delete", "create") if flags else ("create",),
        address=Address(
            module=(), mode="managed", type="t", name="n", index=None, full=address
        ),
        changed=changed,
    )

    return ConfigPlan(name=config, failed=False, changes=(item,))


@pytest.mark.parametrize("width", [50, 80, None])
def test_a_wide_key_keeps_the_borders_aligned(width):
    config = _one('module.m["日本"].t.日本日本日本日本日本日本', config="日本")
    lines = table_lines(render([config], detailed=True, width=width))

    # Positive control: the wide text really is in the table.
    assert any("日本" in line for line in lines)
    assert len({columns(line) for line in lines}) == 1

    if width is not None:
        assert columns(lines[0]) <= width


@pytest.mark.parametrize("encoding", ["ascii", "cp1252"])
def test_unencodable_text_is_escaped_before_layout(encoding):
    config = _one('t.n["é日本"]', config="é日本")
    output = render([config], ascii=True, encoding=encoding)
    lines = table_lines(output)

    # Nothing is left for the writer to escape after the padding was set.
    output.encode(encoding)
    assert "\\u65e5\\u672c" in output
    assert ("é" in output) == (encoding == "cp1252")
    assert len({columns(line) for line in lines}) == 1


def test_a_quoted_key_holding_a_quote_and_a_dot_is_one_piece():
    # Terraform writes the key a"b.c as "a\"b.c"; printable doubles the
    # backslash.
    address = printable('module.m["a\\"b.c"].t.n')

    assert _pieces(address) == ["module.", 'm["a\\\\"b.c"].', "t.", "n"]
    assert _pieces(printable('m["a\\\\"].t')) == ['m["a\\\\\\\\"].', "t"]


def test_a_quoted_key_holding_a_quote_and_a_dot_never_breaks_inside():
    config = _one('module.m["a\\"b.c"].module.long_module_name.t.resource_name')
    lines = table_lines(render([config], width=50))
    addresses = [line.split("│")[4].strip() for line in lines[3:-1]]

    assert len(addresses) > 1
    assert 'm["a\\\\"b.c"].' in addresses or any(
        'm["a\\\\"b.c"]' in a for a in addresses
    )
    assert not any(a.endswith(('["a\\\\"b.', '["a\\\\"b')) for a in addresses)


def test_a_long_attribute_name_is_not_cut_while_the_address_can_wrap():
    name = "x" * 40
    config = _one(
        "module.aaaa.module.bbbb.module.cccc.t.n", changed=(name,), flags=True
    )
    lines = table_lines(render([config], width=100))
    detail = [line.split("│")[5].strip() for line in lines[3:-1]]

    assert any(name in cell for cell in detail)


@pytest.mark.parametrize("group", GROUPS)
def test_the_summary_wraps_to_the_width_and_loses_nothing(group):
    configs = every_case("plans")
    wrapped = render(configs, group, width=WIDTH)
    whole = render(configs, group, width=None)
    block = wrapped.split("\n\n")[-1].splitlines()

    assert len(block) > 1
    assert all(columns(line) <= WIDTH for line in block)
    assert summary_text(wrapped) == whole.splitlines()[-1]
