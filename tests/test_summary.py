import unicodedata
from pathlib import Path

import pytest

from tfplan_view.model import (
    MASK_NEW,
    MASKED,
    Action,
    Address,
    Change,
    ConfigPlan,
    Masked,
    OutputChange,
    load_config,
)
from tfplan_view.sources import Source
from tfplan_view.summary import (
    Counts,
    address_tree,
    change_flags,
    cut,
    display_width,
    encodable,
    group_configs,
    known_values,
    printable,
    summarize,
    table_rows,
    tree_order,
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
        "Summary: 2 failed (broken, also_broken); 1 with changes (+1); "
        "1 no change (quiet)"
    )


def test_summary_says_zero_failed_rather_than_nothing():
    assert summarize([config("quiet")]).line() == (
        "Summary: 0 failed; 0 with changes; 1 no change (quiet)"
    )


def test_only_failed_configs_never_read_as_no_changes():
    line = summarize([config("broken", failed=True)]).line()

    assert "1 failed (broken)" in line
    assert "0 no change" in line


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
    assert value_text(MASKED) == "<masked new data>"
    assert value_text("v") == '"v"'
    assert value_text("line\nbreak") == '"line\\nbreak"'
    assert value_text('say "hi" \\') == '"say \\"hi\\" \\\\"'
    assert value_text(True) == "true"
    assert value_text(1.5) == "1.5"


# --- terminal safety -------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("plain.example", "plain.example"),
        ("a\nb", "a\\nb"),
        ("tab\there\r", "tab\\there\\r"),
        ("back\\slash", "back\\\\slash"),
        ("\U0001d400 math", "\U0001d400 math"),
        ("tag\U000e0041", "tag\\U000e0041"),
        ("lone\ud800", "lone\\ud800"),
        ("private\ue000", "private\ue000"),
        ("unassigned\U000e0080", "unassigned\U000e0080"),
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


# --- a masked value is not a plan string that spells the same --------------


def test_a_real_sensitive_string_is_quoted_and_a_masked_one_bare():
    assert value_text("<masked new data>") == '"<masked new data>"'
    assert value_text(MASKED) == "<masked new data>"

    # Masking is unchanged: the marker still equals and dumps as its text.
    assert MASKED == MASK_NEW
    assert isinstance(MASKED, Masked)


def test_known_values_keep_masked_values_and_keys_apart_from_real_ones():
    after = {
        "real": "<masked new data>",
        "masked": MASKED,
        # Equal as strings, so one map cannot hold both; two maps can.
        "m": {Masked(f"{MASK_NEW}#1"): "v"},
        "n": {f"{MASK_NEW}#1": "w"},
    }

    texts = [(path, value_text(value)) for path, value in known_values(after, {})]

    assert texts == [
        ("m[<masked new data>#1]", '"v"'),
        ("masked", "<masked new data>"),
        ('n["<masked new data>#1"]', '"w"'),
        ("real", '"<masked new data>"'),
    ]


def test_the_marker_reaches_the_model_from_a_real_plan():
    secret = fixture("sensitive")
    in_map = next(c for c in secret.changes if c.address.name == "in_map")

    assert isinstance(in_map.after["input"]["secret"], Masked)
    assert not isinstance(in_map.after["input"]["plain"], Masked)


# --- detailed paths are terminal-safe --------------------------------------


@pytest.mark.parametrize(
    "key", ["csi\x9b[2J", "rtl\u202eoverride", "nl\nforged", "esc\x1b]0;t\x07"]
)
def test_a_hostile_map_key_is_escaped_in_its_path(key):
    [(path, _)] = known_values({"m": {key: "v"}}, {})

    assert path == f"m[{quoted_key(key)}]"
    assert not any(unicodedata.category(char) in {"Cc", "Cf"} for char in path), path


def quoted_key(key: str) -> str:
    return '"' + printable(key) + '"'


# --- entry names -----------------------------------------------------------


def test_many_entries_clash_check_is_by_count():
    tree = address_tree([change(f"r{i % 500}", type_=f"t{i}") for i in range(1000)])

    assert len(tree.entries) == 1000
    assert all("." in e.name for e in tree.entries)


# --- flat rows, for the table ----------------------------------------------


def _addressed(name, index=None, module=(), action=Action.CREATE, type_="t"):
    item = change(name, action, type_=type_, module=module, index=index)
    full = "".join(f"module.{m}" + (f"[{k!r}]" if k else "") + "." for m, k in module)
    full += f"{type_}.{name}" + (f"[{index}]" if index is not None else "")

    return item.model_copy(
        update={"address": item.address.model_copy(update={"full": full})}
    )


def test_rows_sort_by_address_structure_not_text():
    changes = (
        _addressed("disk", 10),
        _addressed("disk", 2),
        _addressed("z", module=(("a", None),)),
        _addressed("b", type_="u"),
        _addressed("a", type_="u"),
        _addressed("b"),
    )

    rows = table_rows([config("c", *changes)], "config")

    # A root resource before any module's; type, then name, then index, and
    # an index by number, so 2 before 10.
    assert [row.address for row in rows] == [
        "t.b",
        "t.disk[2]",
        "t.disk[10]",
        "u.a",
        "u.b",
        "module.a.t.z",
    ]


def test_rows_by_config_keep_config_order_then_action_order():
    first = config("zeta", _addressed("x", action=Action.DELETE), _addressed("y"))
    second = config("alpha", _addressed("w", action=Action.UPDATE))

    rows = table_rows([first, second], "config")

    assert [(r.config, r.action) for r in rows] == [
        ("zeta", Action.CREATE),
        ("zeta", Action.DELETE),
        ("alpha", Action.UPDATE),
    ]


def test_rows_by_action_put_action_first_then_config_order():
    first = config("zeta", _addressed("x", action=Action.DELETE), _addressed("y"))
    second = config("alpha", _addressed("w"))

    rows = table_rows([first, second], "action")

    assert [(r.action, r.config) for r in rows] == [
        (Action.CREATE, "zeta"),
        (Action.CREATE, "alpha"),
        (Action.DELETE, "zeta"),
    ]


def test_failed_and_clean_configs_are_rows_only_by_config():
    configs = [config("broken", failed=True), config("quiet"), config("c", change())]

    by_config = table_rows(configs, "config")
    by_action = table_rows(configs, "action")

    assert [(r.config, r.status) for r in by_config] == [
        ("broken", "failed"),
        ("quiet", "clean"),
        ("c", None),
    ]
    assert [r.config for r in by_action] == ["c"]


def test_rows_carry_flags_changed_attributes_and_outputs():
    replaced = change("r", Action.REPLACE, changed=("id",), create_before_destroy=True)
    output = OutputChange(
        config="c",
        name="o",
        action=Action.REPLACE,
        actions=("delete", "create"),
        after="x",
        after_unknown=False,
        sensitive=False,
    )

    rows = table_rows([config("c", replaced, outputs=(output,))], "config")

    assert (rows[0].flags, rows[0].changed) == (("+/-",), ("id",))
    assert (rows[1].type, rows[1].address) == ("", "output.o")


def test_row_text_is_printable():
    hostile = change("n\nforged", type_="t\x9b", changed=("a\u202e",))
    rows = table_rows([config("c\n", hostile)], "config")

    for text in (rows[0].config, rows[0].type, rows[0].address, *rows[0].changed):
        assert not any(unicodedata.category(c) in {"Cc", "Cf"} for c in text)


# --- terminal columns and encodings ----------------------------------------


@pytest.mark.parametrize(
    ("text", "width"),
    [
        ("ab", 2),
        ("日本", 4),
        ("ｱ", 1),
        ("\uff21", 2),
        ("e\u0301", 1),
        ("🙂", 2),
        ("", 0),
    ],
    ids=["ascii", "cjk", "half-width", "full-width", "combining", "emoji", "empty"],
)
def test_display_width_counts_terminal_columns(text, width):
    assert display_width(text) == width


def test_cut_splits_by_columns_and_always_makes_progress():
    assert cut("日本語x", 3) == ("日", "本語x")
    assert cut("日本語x", 4) == ("日本", "語x")
    assert cut("日", 1) == ("日", "")
    assert cut("abc", 5) == ("abc", "")


@pytest.mark.parametrize(
    ("encoding", "expected"),
    [
        ("ascii", "\\xe9\\u65e5\\u672c"),
        ("cp1252", "é\\u65e5\\u672c"),
        ("utf-8", "é日本"),
        (None, "é日本"),
    ],
)
def test_encodable_escapes_only_what_the_encoding_cannot_write(encoding, expected):
    assert encodable("é日本", encoding) == expected


def test_tree_order_puts_changes_first_then_the_rest_by_name():
    configs = [
        config("quiet"),
        config("z", change()),
        config("B", failed=True),
        config("a", change()),
        config("alpha"),
    ]

    assert [c.name for c in tree_order(configs)] == ["z", "a", "alpha", "B", "quiet"]
