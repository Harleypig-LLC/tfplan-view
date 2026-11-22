from pathlib import Path

import pytest

from tfplan_view.model import (
    MASK,
    Action,
    Address,
    Change,
    ConfigPlan,
    OutputChange,
    load_config,
)
from tfplan_view.sources import Source
from tfplan_view.summary import (
    Counts,
    address_tree,
    change_flags,
    group_configs,
    known_values,
    printable,
    summarize,
    value_text,
)

PLANS = Path(__file__).parent / "fixtures" / "plans"


def fixture(case: str) -> ConfigPlan:
    return load_config(Source(case, PLANS / f"{case}.json"))


def change(
    name="r",
    action=Action.CREATE,
    *,
    type_="terraform_data",
    module=(),
    index=None,
    after=None,
    after_unknown=False,
    **flags,
) -> Change:
    return Change(
        config="c",
        action=action,
        actions=(flags.pop("actions", (action.value,))),
        address=Address(
            module=module,
            mode="managed",
            type=type_,
            name=name,
            index=index,
            full=f"{type_}.{name}",
        ),
        changed=flags.pop("changed", ()),
        after=after,
        after_unknown=after_unknown,
        **flags,
    )


def config(name="c", *changes, failed=False, outputs=()) -> ConfigPlan:
    return ConfigPlan(name=name, failed=failed, changes=changes, outputs=outputs)


# --- counts and the summary line -------------------------------------------


def test_counts_name_every_non_zero_action_in_order():
    counts = Counts.of(
        [
            change(action=Action.DELETE),
            change(action=Action.CREATE),
            change(action=Action.CREATE),
            change(action=Action.REPLACE),
            change(action=Action.MOVE),
        ]
    )

    assert counts.text() == "+2 -/+1 -1 move=1"
    assert counts.total == 5


def test_counts_include_outputs_separately():
    output = OutputChange(
        config="c",
        name="o",
        action=Action.CREATE,
        actions=("create",),
        after="x",
        after_unknown=False,
        sensitive=False,
    )

    assert Counts.of([change()], [output]).text() == "+1 outputs=1"


def test_counts_add():
    total = Counts.of([change()]) + Counts.of([change(), change(action=Action.UPDATE)])

    assert total.text() == "+2 ~1"


def test_summary_names_failed_changed_and_clean():
    summary = summarize(
        [
            config("servers", change()),
            config("broken", failed=True),
            config("quiet"),
            config("also_broken", failed=True),
        ]
    )

    assert summary.line() == (
        "Summary: 2 failed (broken, also_broken); 1 with changes (+1); 1 clean (quiet)"
    )


def test_summary_says_zero_failed_rather_than_nothing():
    assert summarize([config("quiet")]).line() == (
        "Summary: 0 failed; 0 with changes; 1 clean (quiet)"
    )


def test_only_failed_configs_never_read_as_no_changes():
    line = summarize([config("broken", failed=True)]).line()

    assert "1 failed (broken)" in line
    assert "0 clean" in line


# --- flags -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"action": Action.CREATE}, ()),
        ({"action": Action.REPLACE}, ("-/+",)),
        ({"action": Action.REPLACE, "create_before_destroy": True}, ("+/-",)),
        ({"action": Action.REPLACE, "forget": True}, ("-/+", "forgets old")),
        ({"action": Action.UPDATE, "importing": True}, ("importing",)),
        ({"action": Action.IMPORT, "importing": True}, ()),
        ({"action": Action.MOVE, "previous_address": "x.old"}, ("from x.old",)),
        ({"action": Action.DELETE, "deposed": "0a1b"}, ("deposed 0a1b",)),
        (
            {"action": Action.OTHER, "actions": ("renew", "x")},
            ("actions: renew, x",),
        ),
    ],
    ids=[
        "none",
        "replace",
        "replace-cbd",
        "replace-forgets",
        "update-importing",
        "import",
        "move",
        "deposed",
        "other",
    ],
)
def test_change_flags(kwargs, expected):
    assert change_flags(change(**kwargs)) == expected


# --- entries and nesting ---------------------------------------------------


def test_entries_name_resources_and_qualify_a_clash_with_the_type():
    tree = address_tree(
        [
            change("web", type_="aws_instance"),
            change("web", type_="aws_eip"),
            change("db"),
            change("disk", index=1),
            change("disk", index=0),
            change("site", index="a b"),
        ]
    )

    assert [e.name for e in tree.entries] == [
        "db",
        "disk[0]",
        "disk[1]",
        'site["a b"]',
        "aws_eip.web",
        "aws_instance.web",
    ]


def test_entry_label_has_flags_and_changed_names_never_values():
    [entry] = address_tree(
        [
            change(
                "x",
                Action.REPLACE,
                changed=("tags",),
                after={"tags": ["secret-ish-value"]},
            )
        ]
    ).entries

    assert entry.label() == "x (-/+): tags"


def test_address_tree_nests_by_module_then_key():
    tree = address_tree(
        [
            change("instance", module=(("hosts", "b.example"),)),
            change("boot", module=(("hosts", "a.example"),)),
            change("disk", module=(("hosts", "a.example"), ("disks", None))),
            change("n", module=(("pool", 10),)),
            change("n", module=(("pool", 2),)),
            change("root"),
        ]
    )

    assert [e.name for e in tree.entries] == ["root"]
    assert [c.label for c in tree.children] == ["hosts", "pool"]

    hosts, pool = tree.children
    assert [c.label for c in hosts.children] == ["a.example", "b.example"]
    assert [c.label for c in pool.children] == ["[2]", "[10]"]

    a = hosts.children[0]
    assert [e.name for e in a.entries] == ["boot"]
    assert [c.label for c in a.children] == ["disks"]


def test_an_odd_module_key_is_quoted():
    tree = address_tree([change("r", module=(("m", 'a "b"'),))])

    assert tree.children[0].children[0].label == '"a \\"b\\""'


# --- grouping --------------------------------------------------------------


def test_group_by_config_keeps_order_and_every_config():
    groups = group_configs(
        [
            config("z", change(action=Action.DELETE), change()),
            config("broken", failed=True),
            config("quiet"),
        ],
        "config",
    )

    assert [(g.label, g.failed, g.clean) for g in groups] == [
        ("z", False, False),
        ("broken", True, False),
        ("quiet", False, True),
    ]
    assert [b.action for b in groups[0].buckets] == [Action.CREATE, Action.DELETE]


def test_group_by_action_lists_only_actions_that_occur():
    groups = group_configs(
        [
            config("b", change(action=Action.DELETE)),
            config("a", change(action=Action.DELETE), change()),
            config("broken", failed=True),
        ],
        "action",
    )

    assert [g.label for g in groups] == ["create", "delete"]
    assert [b.config for b in groups[1].buckets] == ["b", "a"]
    assert groups[1].counts.text() == "-2"


def test_group_by_action_buckets_outputs_with_their_action():
    groups = group_configs([fixture("empty_unknown")], "action")
    create = next(g for g in groups if g.label == "create")

    assert [o.name for o in create.buckets[0].outputs] == ["empty_out", "unknown_out"]


# --- known values ----------------------------------------------------------


def test_known_values_drop_empty_null_and_unknown_at_any_depth():
    after = {
        "empty_string": "",
        "empty_list": [],
        "empty_map": {},
        "null": None,
        "known": "v",
        "zero": 0,
        "false": False,
        "nested": {"empty": [], "only_empty": {"x": ""}, "kept": 1},
        "list": ["a", "", None, {"b": "c"}],
        "partly": {"known": "k"},
    }
    unknown = {"partly": {"later": True}, "list": [False, False, False, {}]}

    assert known_values(after, unknown) == [
        ("false", False),
        ("known", "v"),
        ("list[0]", "a"),
        ("list[3].b", "c"),
        ("nested.kept", 1),
        ("partly.known", "k"),
        ("zero", 0),
    ]


def test_a_value_unknown_at_its_own_path_is_dropped_even_if_present():
    assert known_values({"a": "x", "b": "y"}, {"a": True}) == [("b", "y")]


def test_a_whole_unknown_value_shows_nothing():
    assert known_values(None, True) == []
    assert known_values("x", True) == []


def test_a_scalar_value_has_the_empty_path():
    assert known_values("x", False) == [("", "x")]


def test_odd_keys_are_quoted_in_paths():
    assert known_values({"a b": {"c.d": 1}}, {}) == [('["a b"]["c.d"]', 1)]


def test_value_text_shows_a_mask_bare_and_everything_else_as_json():
    assert value_text(MASK) == "(sensitive)"
    assert value_text("v") == '"v"'
    assert value_text("line\nbreak") == '"line\\nbreak"'
    assert value_text(True) == "true"
    assert value_text(1.5) == "1.5"


# --- terminal safety -------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("plain.example", "plain.example"),
        ("a\nb", "a\\x0ab"),
        ("\x1b[31mred", "\\x1b[31mred"),
        ("csi\x9b", "csi\\x9b"),
        ("rtl‮override", "rtl\\u202eoverride"),
        ("unicodé", "unicodé"),
    ],
)
def test_printable_escapes_control_and_format_characters(text, expected):
    assert printable(text) == expected


def test_value_text_escapes_what_json_leaves_raw():
    # json.dumps(ensure_ascii=False) keeps C1 controls and DEL as they are.
    assert value_text("a\x9bb\x7f") == '"a\\x9bb\\x7f"'
