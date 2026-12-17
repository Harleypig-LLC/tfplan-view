"""The tree as an object path (#33), drawn from synthetic changes.

Each test names, in a comment, the change to the code that turns it red.
"""

from pathlib import Path

import pytest

from tfplan_view.model import (
    MASKED,
    MASKED_OLD,
    Action,
    Address,
    Change,
    ConfigPlan,
    ListPairs,
    Masked,
    OutputChange,
    build_config,
    load_config,
)
from tfplan_view.object_tree import TIMES
from tfplan_view.render_tree import render_tree
from tfplan_view.sources import Plan, Source
from tfplan_view.summary import GroupBy


def change(
    module=(),
    type_="x_thing",
    name="this",
    index=None,
    action=Action.CREATE,
    before=None,
    after=None,
    unknown=None,
    changed=(),
    replace_paths=(),
    create_before_destroy=False,
    importing=False,
    previous_address=None,
):
    actions = {
        Action.CREATE: ("create",),
        Action.UPDATE: ("update",),
        Action.DELETE: ("delete",),
        Action.REPLACE: (
            ("create", "delete") if create_before_destroy else ("delete", "create")
        ),
    }.get(action, ("no-op",))

    return Change(
        config="c",
        action=action,
        actions=actions,
        address=Address(
            module=tuple(module),
            mode="managed",
            type=type_,
            name=name,
            index=index,
            full=f"{module}.{type_}.{name}[{index}]",
        ),
        changed=tuple(changed),
        before=before,
        after=after if after is not None else {},
        after_unknown=unknown if unknown is not None else {},
        replace_paths=tuple(tuple(p) for p in replace_paths),
        create_before_destroy=create_before_destroy,
        importing=importing,
        previous_address=previous_address,
    )


def tree(*changes, outputs=(), detailed=False, group: GroupBy = "config", ascii=False):
    config = ConfigPlan(
        name="c", failed=False, changes=tuple(changes), outputs=tuple(outputs)
    )
    # Shown, since these tests are about how the outputs node is drawn.
    text = render_tree(
        [config],
        group=group,
        detailed=detailed,
        color=False,
        ascii=ascii,
        width=None,
        outputs=True,
    )

    # Drop the summary line and the blank line before it.
    return text.rsplit("\n\n", 1)[0].split("\n")[1:]


HOSTS_A = (("hosts", "a.example"),)


# --- address to path -------------------------------------------------------


def test_nested_modules_drop_the_module_keyword_and_the_lone_resource():
    # Red if `module.` stays, or the lone resource's type.name is kept.
    lines = tree(
        change(module=(("hosts", "a.example"), ("firewall", None))),
        detailed=True,
    )

    assert lines == [
        "└── hosts",
        "    └── a.example",
        "        └── firewall  (create)",
    ]


def test_a_for_each_key_is_an_object_key_and_a_count_index_an_element():
    # Red if a count index is shown as `[0]` rather than an element `-`, or a
    # plain for_each key quoted.
    lines = tree(
        change(module=(("hosts", "a.example"), ("disk", 0))),
        change(module=(("hosts", "a.example"), ("disk", 1))),
        detailed=True,
    )

    assert lines == [
        "└── hosts",
        "    └── a.example",
        "        └── disk",
        "            ├── -  (create)",
        "            └── -  (create)",
    ]


def _key_line(key):
    lines = tree(change(type_="x_thing", name="this", index=key), detailed=True)

    return lines[1]


@pytest.mark.parametrize("key", ["harleydev.com", "a b", 'say "hi"', "-x", "masked"])
def test_a_for_each_key_is_bare(key):
    # Red if a plain key is quoted, as the address syntax would write it (#38).
    assert _key_line(key) == f"    └── {key}  (create)"


@pytest.mark.parametrize(
    "key",
    [
        "-",
        "<masked new data>",
        "<masked old data>",
        "<masked",
        "<maskedx",
        "",
        "(known after apply)",
        " lead",
        "trail ",
    ],
)
def test_a_key_that_would_read_as_something_else_keeps_its_quotes(key):
    # Red if `-` (the element marker), a plan key spelling a mask or the
    # unknown marker, one with edge whitespace, or an empty key, which
    # would leave no label, is drawn bare.
    assert _key_line(key) == f'    └── "{key}"  (create)'


@pytest.mark.parametrize(
    ("key", "shown"),
    [("a\nb", "a\\nb"), ("a\x1bb", "a\\x1bb"), ("a\u202eb", "a\\u202eb")],
)
def test_a_bare_key_still_escapes_control_and_format_characters(key, shown):
    # Red if dropping the quotes also drops the escaping: a newline would
    # forge a tree line, an ESC drive the terminal.
    assert _key_line(key) == f"    └── {shown}  (create)"


def test_a_bare_key_doubles_a_backslash():
    # Red if the backslash is not doubled, so a key spelling `\n` would
    # read as an escape this tool made.
    assert _key_line("a\\nb") == "    └── a\\\\nb  (create)"


# --- values are bare too, under the same rule as keys (#40) ---------------


def _value_line(value):
    return tree(change(after={"v": value}), detailed=True)[1]


@pytest.mark.parametrize(
    "value", ["sda", "linode/ubuntu26.04", "0.0.0.0/0", "300", 'say "hi"', "a b"]
)
def test_a_string_value_is_bare(value):
    # Red if a plan string is quoted, as the table writes it.
    assert _value_line(value) == f"    └── v = {value}"


@pytest.mark.parametrize(
    "value",
    [
        "-",
        "<masked new data>",
        "<masked",
        "(known after apply)",
        " lead",
        "trail ",
        "\tlead",
        " ",
    ],
)
def test_a_value_that_would_read_as_the_trees_own_text_keeps_its_quotes(value):
    # Red if any one exception is dropped: bare, `-` reads as an element,
    # `<masked…` as a mask, `(known after apply)` as an unknown, and
    # edge whitespace does not show at all.
    escaped = value.replace("\t", "\\t")

    assert _value_line(value) == f'    └── v = "{escaped}"'


@pytest.mark.parametrize(
    ("value", "shown"),
    [("a\nb", "a\\nb"), ("a\x1bb", "a\\x1bb"), ("a\u202eb", "a\\u202eb")],
)
def test_a_bare_value_still_escapes_control_and_format_characters(value, shown):
    # Red if dropping the quotes also drops the escaping.
    assert _value_line(value) == f"    └── v = {shown}"


def test_a_bare_value_doubles_a_backslash():
    # Red if the backslash is not doubled.
    assert _value_line("a\\nb") == "    └── v = a\\\\nb"


def test_both_sides_of_a_difference_are_bare():
    # Red if either side of the arrow keeps its quotes.
    lines = tree(
        change(
            action=Action.UPDATE,
            before={"image": "linode/ubuntu24.04"},
            after={"image": "linode/ubuntu26.04"},
        ),
        detailed=True,
    )

    assert lines[1] == "    └── image = linode/ubuntu24.04 → linode/ubuntu26.04"


def test_a_difference_quotes_only_the_side_that_needs_it():
    # Red if the exception is applied to the whole line, not per side.
    lines = tree(
        change(action=Action.UPDATE, before={"v": "-"}, after={"v": "x"}),
        detailed=True,
    )

    assert lines[1] == '    └── v = "-" → x'


# --- map keys inside values follow the same rule ---------------------------


def _map_key_line(key):
    return tree(change(after={"m": {key: 1}}), detailed=True)[2]


@pytest.mark.parametrize("key", ["a.example", "a b", 'say "hi"', "-x", "300"])
def test_a_map_key_is_bare(key):
    # Red if a map key that is not an identifier is quoted, as before.
    assert _map_key_line(key) == f"        └── {key} = 1"


@pytest.mark.parametrize(
    "key",
    ["-", "<masked new data>", "<masked", "(known after apply)", " lead", "trail ", ""],
)
def test_a_map_key_that_would_read_as_something_else_keeps_its_quotes(key):
    # Red if any one exception is dropped, the empty key included: bare,
    # it would leave the line starting ` = `.
    assert _map_key_line(key) == f'        └── "{key}" = 1'


def test_a_masked_map_key_is_its_marker():
    # Red if a masked map key is quoted as plan text would be.
    key = Masked("<masked new data>#1")

    assert _map_key_line(key) == "        └── <masked new data>#1 = 1"


def test_a_bare_map_key_holding_an_equals_sign_still_splits_the_diff():
    # Red if a difference finds its value by splitting at the first ` = `:
    # a bare key `a = b` would leave `b = 1` as the old value.
    lines = tree(
        change(action=Action.UPDATE, before={"a = b": 1}, after={"a = b": 2}),
        detailed=True,
    )

    assert lines[1] == "    └── a = b = 1 → 2"


def test_a_root_resource_keeps_type_and_name():
    # Red if a root resource loses its type.name.
    assert tree(change(type_="x_user", name="admin")) == ["└── x_user.admin  (create)"]


def test_a_root_resource_with_count_is_an_array():
    lines = tree(change(name="w", index=0), change(name="w", index=1), detailed=True)

    assert lines == ["└── x_thing.w", "    ├── -  (create)", "    └── -  (create)"]


def test_two_resources_in_one_instance_keep_their_names():
    # Red if crowding is not detected and both collapse onto the instance.
    lines = tree(
        change(module=HOSTS_A, type_="x_disk", name="boot"),
        change(module=HOSTS_A, type_="x_vm", name="vm"),
        detailed=True,
    )

    assert lines == [
        "└── hosts",
        "    └── a.example",
        "        ├── boot  (create)",
        "        └── vm  (create)",
    ]


def test_two_resources_sharing_a_name_are_qualified_by_type():
    # Red if a shared name is not qualified: two `this` nodes would merge.
    lines = tree(
        change(module=HOSTS_A, type_="x_disk", name="this"),
        change(module=HOSTS_A, type_="x_vm", name="this"),
        detailed=True,
    )

    assert lines[2:] == [
        "        ├── x_disk.this  (create)",
        "        └── x_vm.this  (create)",
    ]


def test_the_instances_of_one_resource_are_not_crowding():
    # Red if crowded_instances counts instances rather than resources: the
    # name `disk` would appear under `disks`.
    lines = tree(
        change(module=(("disks", None),), name="disk", index=0),
        change(module=(("disks", None),), name="disk", index=1),
        detailed=True,
    )

    assert lines == ["└── disks", "    ├── -  (create)", "    └── -  (create)"]


def test_a_masked_key_is_bare():
    lines = tree(change(module=(("m", Masked("<masked new data>#1")),)))

    assert lines == ["└── m", "    └── <masked new data>#1  (create)"]


# --- values on a create ----------------------------------------------------


def test_a_create_leaves_out_empty_and_unknown_values():
    # Red if _is_empty or the unknown check in value_nodes is dropped.
    lines = tree(
        change(
            after={
                "a": None,
                "b": "",
                "c": [],
                "d": {},
                "e": {"f": None, "g": [""]},
                "h": "kept",
                "list": ["x", {"k": 1}],
            },
            unknown={"id": True, "h": False},
        ),
        detailed=True,
    )

    assert lines == [
        "└── x_thing.this  (create)",
        "    ├── h = kept",
        "    └── list",
        "        ├── x",
        "        └── -",
        "            └── k = 1",
    ]


def test_a_masked_scalar_and_a_masked_object_are_one_line_each():
    # Red if a mask is quoted, or a masked object is walked into.
    lines = tree(change(after={"pw": MASKED, "creds": MASKED}), detailed=True)

    assert lines == [
        "└── x_thing.this  (create)",
        "    ├── creds = <masked new data>",
        "    └── pw = <masked new data>",
    ]


def test_a_plan_string_spelling_the_mask_is_quoted():
    lines = tree(change(after={"real": "<masked new data>"}), detailed=True)

    assert lines[-1] == '    └── real = "<masked new data>"'


# --- updates and replaces --------------------------------------------------


def test_an_update_shows_only_what_changed():
    # Red if unchanged attributes are listed, or old → new is not drawn.
    lines = tree(
        change(
            action=Action.UPDATE,
            before={"same": 1, "size": 10, "gone": "x", "id": "9"},
            after={"same": 1, "size": 20, "new": "y"},
            unknown={"id": True},
        ),
        detailed=True,
    )

    assert lines == [
        "└── x_thing.this  (update)",
        "    ├── gone = x  (removed)",
        "    ├── id = 9 → (known after apply)",
        "    ├── new = y  (added)",
        "    └── size = 10 → 20",
    ]


def test_an_unknown_with_no_known_before_is_left_out_of_an_update():
    # Red if _becomes_unknown draws a value nothing knew.
    lines = tree(
        change(
            action=Action.UPDATE, before={"a": 1}, after={"a": 2}, unknown={"z": True}
        ),
        detailed=True,
    )

    assert lines == ["└── x_thing.this  (update)", "    └── a = 1 → 2"]


def test_list_elements_pair_by_label():
    # Red if pairing is dropped: the ssh rule would show removed and added.
    before = {
        "rules": [
            {"label": "ssh", "ports": "22", "ipv4": ["0.0.0.0/0"]},
            {"label": "http", "ports": "80", "ipv4": ["0.0.0.0/0"]},
        ]
    }
    after = {
        "rules": [
            {"label": "ssh", "ports": "22", "ipv4": ["10.0.0.1/32"]},
            {"label": "http", "ports": "80", "ipv4": ["0.0.0.0/0"]},
            {"label": "https", "ports": "443", "ipv4": ["0.0.0.0/0"]},
        ]
    }
    lines = tree(
        change(action=Action.UPDATE, before=before, after=after), detailed=True
    )

    assert lines == [
        "└── x_thing.this  (update)",
        "    └── rules",
        "        ├── - ssh",
        "        │   └── ipv4",
        "        │       ├── 0.0.0.0/0  (removed)",
        "        │       └── 10.0.0.1/32  (added)",
        "        └── - https  (added)",
        "            ├── ipv4",
        "            │   └── 0.0.0.0/0",
        "            └── ports = 443",
    ]


def test_list_elements_pair_by_name_then_id():
    before = {"l": [{"name": "a", "v": 1}]}
    after = {"l": [{"name": "a", "v": 2}]}
    lines = tree(
        change(action=Action.UPDATE, before=before, after=after), detailed=True
    )

    assert "            ├── name = a  (changed)" in lines


def test_elements_with_no_pairing_key_are_whole():
    # Red if the fallback pairs by position: v would show 1 → 2.
    before = {"l": [{"v": 1}]}
    after = {"l": [{"v": 2}]}
    lines = tree(
        change(action=Action.UPDATE, before=before, after=after), detailed=True
    )

    assert lines == [
        "└── x_thing.this  (update)",
        "    └── l",
        "        ├── -  (removed)",
        "        │   └── v = 1",
        "        └── -  (added)",
        "            └── v = 2",
    ]


def test_an_unkeyed_list_leaves_out_only_the_pairs_the_model_names():
    # Red if the tree pairs the elements itself rather than reading the
    # model's pairs (#61): `a` equals `a`, but only `b` is named unchanged.
    plain = change(
        action=Action.UPDATE, before={"l": ["a", "b"]}, after={"l": ["a", "b"]}
    )
    record = (ListPairs(path=("l",), pairs=((1, 1),)),)
    lines = tree(plain.model_copy(update={"list_pairs": record}), detailed=True)

    assert lines == [
        "└── x_thing.this  (update)",
        "    └── l",
        "        ├── a  (removed)",
        "        └── a  (added)",
    ]


# --- an element named by its label (#39) -----------------------------------


def _rules(*labels):
    return {"inbound": [{"label": lb, "protocol": "TCP"} for lb in labels]}


def test_list_elements_show_their_label():
    # Red if an element's label is not put on its node, or its own
    # `label = ...` line is kept as well.
    lines = tree(change(after=_rules("ssh", "http", "https", "icmp")), detailed=True)

    assert lines == [
        "└── x_thing.this  (create)",
        "    └── inbound",
        "        ├── - ssh",
        "        │   └── protocol = TCP",
        "        ├── - http",
        "        │   └── protocol = TCP",
        "        ├── - https",
        "        │   └── protocol = TCP",
        "        └── - icmp",
        "            └── protocol = TCP",
    ]


def test_an_element_with_only_a_label_is_still_shown():
    # Red if dropping the label line leaves an empty element that is cut.
    assert tree(change(after={"l": [{"label": "ssh"}]}), detailed=True) == [
        "└── x_thing.this  (create)",
        "    └── l",
        "        └── - ssh",
    ]


@pytest.mark.parametrize("detailed", [False, True], ids=["compact", "detailed"])
def test_a_count_instance_shows_its_label(detailed):
    # Red if a count index is drawn `-` when its resource has a label, or
    # its label line repeats under it.
    lines = tree(
        change(
            module=(("hosts", None),),
            index=0,
            after={"label": "harleydev-com-boot", "size": 10},
        ),
        detailed=detailed,
    )

    head = ["└── hosts", "    └── - harleydev-com-boot  (create)"]

    assert lines == ([*head, "        └── size = 10"] if detailed else head)


def test_a_count_module_instance_holding_one_resource_shows_its_label():
    # module.boot_disk[0].x_thing.this: the resource's own step is gone,
    # so the instance's element is the resource. Red if only a resource's
    # own count index is labelled, as the real servers plan showed.
    lines = tree(
        change(module=(("boot_disk", 0),), after={"label": "a-boot", "size": 1}),
        detailed=True,
    )

    assert lines == [
        "└── boot_disk",
        "    └── - a-boot  (create)",
        "        └── size = 1",
    ]


def test_a_deleted_count_instance_shows_its_old_label():
    lines = tree(
        change(action=Action.DELETE, index=0, before={"label": "old-boot"}),
        detailed=True,
    )

    assert lines == ["└── x_thing.this", "    └── - old-boot  (delete)"]


def test_a_changed_label_shows_old_to_new_on_the_element():
    # Red if a relabelled element loses its node (nothing else changed), or
    # keeps an inner `label` line.
    before = {"inbound": [{"label": "http", "ports": "80"}]}
    after = {"inbound": [{"label": "https", "ports": "80"}]}
    lines = tree(
        change(action=Action.UPDATE, before=before, after=after), detailed=True
    )

    assert lines == [
        "└── x_thing.this  (update)",
        "    └── inbound",
        "        └── - http → https",
    ]


def test_a_changed_label_shows_old_to_new_on_a_count_instance():
    lines = tree(
        change(
            action=Action.UPDATE,
            index=0,
            before={"label": "http", "size": 1},
            after={"label": "https", "size": 2},
        ),
        detailed=True,
    )

    assert lines == [
        "└── x_thing.this",
        "    └── - http → https  (update)",
        "        └── size = 1 → 2",
    ]


@pytest.mark.parametrize(
    ("element", "inner"),
    [
        ({"protocol": "TCP"}, []),
        ({"label": "", "protocol": "TCP"}, []),
        ({"label": 7, "protocol": "TCP"}, ["        │   ├── label = 7"]),
        (
            {"label": ["a"], "protocol": "TCP"},
            ["        │   ├── label", "        │   │   └── a"],
        ),
    ],
    ids=["missing", "empty", "number", "list"],
)
def test_an_element_without_a_string_label_stays_a_bare_marker(element, inner):
    # Red if a missing, empty or non-string label names the element.
    lines = tree(change(after={"l": [element, {"label": "ssh"}]}), detailed=True)

    assert lines == [
        "└── x_thing.this  (create)",
        "    └── l",
        "        ├── -",
        *inner,
        "        │   └── protocol = TCP",
        "        └── - ssh",
    ]


def test_a_masked_label_names_the_element_by_its_marker():
    # Red if a masked label is quoted, dropped, or shows the wrong side.
    before = {"l": [{"label": MASKED_OLD, "v": 1}]}
    after = {"l": [{"label": MASKED, "v": 2}, {"label": "kept", "v": 3}]}

    created = tree(change(after=after), detailed=True)
    updated = tree(
        change(action=Action.UPDATE, before=before, after={"l": []}), detailed=True
    )

    assert "        ├── - <masked new data>" in created
    assert "        └── - <masked old data>  (removed)" in updated


def test_a_label_masked_on_both_sides_and_equal_shows_no_arrow():
    # Red if the model's equal-masks finding is ignored for the label.
    lines = tree(
        change(
            action=Action.UPDATE,
            index=0,
            before={"label": MASKED_OLD, "size": 1},
            after={"label": MASKED, "size": 2},
        ).model_copy(update={"unchanged": (("label",),)}),
        detailed=True,
    )

    assert lines[1] == "    └── - <masked new data>  (update)"


# A list element's label masked on both sides goes through _Diff._map. A
# masked label cannot pair, so these elements pair by name, and a changed
# element carries its `name = …  (changed)` line.
_RULES_PATH = ("rules", 0, "label")


def _masked_rules(before, after, unchanged=(_RULES_PATH,)):
    return tree(
        change(
            action=Action.UPDATE, before={"rules": before}, after={"rules": after}
        ).model_copy(update={"unchanged": unchanged}),
        detailed=True,
    )


def test_an_element_whose_equal_masked_label_is_all_it_has_changed_is_left_out():
    # Red if the model's equal-masks finding is ignored for an element's
    # label: `a` would read as relabelled and be drawn.
    lines = _masked_rules(
        [{"name": "a", "label": MASKED_OLD}, {"name": "b", "v": 1}],
        [{"name": "a", "label": MASKED}, {"name": "b", "v": 2}],
    )

    assert lines == [
        "└── x_thing.this  (update)",
        "    └── rules",
        "        └── -",
        "            ├── name = b  (changed)",
        "            └── v = 1 → 2",
    ]


def test_an_element_whose_equal_masked_label_kept_shows_only_what_changed():
    # Red if the equal-masks finding is ignored (an arrow on the node), or
    # a masked label stops naming the element (a bare `-`).
    lines = _masked_rules(
        [{"name": "a", "label": MASKED_OLD, "v": 1}],
        [{"name": "a", "label": MASKED, "v": 2}],
    )

    assert lines == [
        "└── x_thing.this  (update)",
        "    └── rules",
        "        └── - <masked new data>",
        "            ├── name = a  (changed)",
        "            └── v = 1 → 2",
    ]


def test_an_element_whose_masked_label_changed_shows_old_to_new():
    # Red if every label masked on both sides is taken as equal.
    lines = _masked_rules(
        [{"name": "a", "label": MASKED_OLD}],
        [{"name": "a", "label": MASKED}],
        unchanged=(),
    )

    assert lines == [
        "└── x_thing.this  (update)",
        "    └── rules",
        "        └── - <masked old data> → <masked new data>",
        "            └── name = a  (changed)",
    ]


@pytest.mark.parametrize(
    ("label", "shown"),
    [
        ("-", '"-"'),
        ("<masked new data>", '"<masked new data>"'),
        ("<maskedx", '"<maskedx"'),
        ("a\nb", "a\\nb"),
    ],
)
def test_a_label_that_would_read_as_something_else_is_quoted(label, shown):
    # Red if `-` reads as a second marker, a plan label as a mask, or a
    # control character reaches the terminal.
    lines = tree(change(after={"l": [{"label": label}]}), detailed=True)

    assert lines[-1] == f"        └── - {shown}"


def test_masked_pairing_values_do_not_pair():
    # Two masked labels compare equal, so pairing on them would merge rules.
    before = {"l": [{"label": MASKED_OLD, "v": 1}, {"label": MASKED_OLD, "v": 3}]}
    after = {"l": [{"label": MASKED, "v": 2}, {"label": MASKED, "v": 3}]}
    lines = tree(
        change(action=Action.UPDATE, before=before, after=after), detailed=True
    )

    assert "(changed)" not in "\n".join(lines)
    assert "        ├── - <masked old data>  (removed)" in lines


def test_a_value_masked_on_both_sides_shows_old_to_new():
    # Nothing records whether two masks hid the same thing, so a value
    # masked on both sides always shows its markers. Red if masks are
    # compared as equal (a rotated password would vanish) or if the old
    # side shows the new marker.
    lines = tree(
        change(
            action=Action.UPDATE,
            before={"pw": MASKED_OLD, "m": {"k": MASKED_OLD}},
            after={"pw": MASKED, "m": {"k": MASKED}},
        ),
        detailed=True,
    )

    assert lines == [
        "└── x_thing.this  (update)",
        "    ├── m",
        "    │   └── k = <masked old data> → <masked new data>",
        "    └── pw = <masked old data> → <masked new data>",
    ]


def test_a_replace_marks_what_forces_it():
    # Red if replace_paths are not read.
    lines = tree(
        change(
            action=Action.REPLACE,
            before={"image": "old", "size": 1},
            after={"image": "new", "size": 2},
            replace_paths=[["image"]],
        ),
        detailed=True,
    )

    assert lines == [
        "└── x_thing.this  (replace)",
        "    ├── image = old → new  (forces replacement)",
        "    └── size = 1 → 2",
    ]


def test_both_replace_orders():
    # Red if create-before-destroy loses its flag, or delete-first gains one.
    first = tree(change(action=Action.REPLACE, name="a", before={}, after={}))
    second = tree(
        change(
            action=Action.REPLACE,
            name="b",
            before={},
            after={},
            create_before_destroy=True,
        )
    )

    assert first == ["└── x_thing.a  (replace)"]
    assert second == ["└── x_thing.b  (replace, new one first)"]


# --- the compact view ------------------------------------------------------


def _servers():
    return [
        change(module=(("hosts", "a.example"), ("disk", 0))),
        change(module=(("hosts", "a.example"), ("disk", 1)), action=Action.REPLACE),
        change(module=(("hosts", "a.example"), ("disk", 2)), action=Action.REPLACE),
        change(module=(("hosts", "a.example"), ("fw", None), ("rules", None))),
        change(module=(("hosts", "a.example"), ("fw", None)), name="x"),
        change(module=(("hosts", "a.example"), ("fw", None)), name="y"),
    ]


def test_the_compact_view_rolls_up_below_the_module_key_and_one_level():
    # Red if compact_depth is wrong, or rolled_up does not count.
    lines = tree(*_servers())

    assert lines == [
        "└── hosts",
        "    └── a.example",
        f"        ├── disk  (create, replace {TIMES}2)",
        f"        └── fw  (create {TIMES}3)",
    ]


def test_compact_depth_without_a_key_is_the_call_and_one_level():
    lines = tree(
        change(module=(("net", None), ("fw", None), ("deep", None))),
        change(module=(("net", None), ("vpc", None))),
    )

    assert lines == ["└── net", "    ├── fw  (create)", "    └── vpc  (create)"]


def test_a_roll_up_with_flags_separates_tags_with_semicolons():
    lines = tree(
        change(module=(("m", None), ("a", None))),
        change(
            module=(("m", None), ("a", None), ("b", None)),
            importing=True,
            action=Action.UPDATE,
        ),
    )

    assert lines == ["└── m", "    └── a  (create; update, importing)"]


def test_ascii_draws_the_count_and_the_arrow_in_ascii():
    # Red if --ascii lets the multiplication sign or the arrow through.
    compact = tree(*_servers(), ascii=True)
    detailed = tree(
        change(action=Action.UPDATE, before={"a": 1}, after={"a": 2}),
        detailed=True,
        ascii=True,
    )

    assert "(create, replace x2)" in compact[2]
    assert detailed[-1] == "    `-- a = 1 -> 2"


# --- the two groupings -----------------------------------------------------


def test_grouping_by_config_puts_the_object_under_the_config():
    text = render_tree(
        [ConfigPlan(name="c", failed=False, changes=tuple(_servers()))],
        group="config",
        detailed=False,
        color=False,
        width=None,
    )

    assert text.startswith("c  +4 -/+2\n└── hosts\n    └── a.example\n")


def test_grouping_by_action_drops_the_action_from_each_node():
    # Red if with_action is ignored: `(create)` would repeat the parent.
    text = render_tree(
        [ConfigPlan(name="c", failed=False, changes=tuple(_servers()))],
        group="action",
        detailed=False,
        color=False,
        width=None,
    )

    assert text.split("\n\n")[0].split("\n") == [
        "create  +4",
        "└── c  +4",
        "    └── hosts",
        "        └── a.example",
        "            ├── disk",
        f"            └── fw  ({TIMES}3)",
        "replace  -/+2",
        "└── c  -/+2",
        "    └── hosts",
        "        └── a.example",
        f"            └── disk  ({TIMES}2)",
    ]


def test_grouping_by_action_keeps_the_flags():
    text = render_tree(
        [
            ConfigPlan(
                name="c",
                failed=False,
                changes=(
                    change(
                        action=Action.REPLACE,
                        before={},
                        after={},
                        create_before_destroy=True,
                    ),
                ),
            )
        ],
        group="action",
        detailed=True,
        color=False,
        width=None,
    )

    assert "    └── x_thing.this  (new one first)\n" in text


def test_grouping_by_action_keeps_the_name_a_crowded_instance_shows():
    # Crowding is the config's, so a bucket holding one of two resources
    # still names it. Red if render_tree passes the bucket's own crowding.
    text = render_tree(
        [
            ConfigPlan(
                name="c",
                failed=False,
                changes=(
                    change(module=HOSTS_A, name="a"),
                    change(module=HOSTS_A, name="b", action=Action.DELETE),
                ),
            )
        ],
        group="action",
        detailed=False,
        color=False,
        width=None,
    )

    assert "        └── a.example\n            └── a\n" in text


# --- outputs ---------------------------------------------------------------


def output(name, action, after, before=None, unknown=False):
    return OutputChange(
        config="c",
        name=name,
        action=action,
        actions=(action.value,),
        before=before,
        after=after,
        after_unknown=unknown,
        sensitive=False,
    )


def test_outputs_sit_last_under_an_output_changes_node():
    # Red if outputs sort among the resources, or are not nested.
    lines = tree(
        change(type_="z_last", name="r"),
        outputs=[
            output("ip", Action.CREATE, "10.0.0.1"),
            output("cfg", Action.UPDATE, {"a": 2}, before={"a": 1}),
            output("pw", Action.UPDATE, MASKED, before=MASKED_OLD),
        ],
        detailed=True,
    )

    assert lines == [
        "├── z_last.r  (create)",
        "│",
        "└── output changes",
        "    ├── cfg  (update)",
        "    │   └── a = 1 → 2",
        "    ├── ip = 10.0.0.1  (create)",
        "    └── pw = <masked old data> → <masked new data>  (update)",
    ]


# --- marked empty values: the empty rule outranks the mark -----------------


def _plan(actions, before, after, before_sensitive, after_sensitive):
    return {
        "format_version": "1.2",
        "configuration": {"root_module": {}},
        "resource_changes": [
            {
                "address": "x_disk.a",
                "mode": "managed",
                "type": "x_disk",
                "name": "a",
                "change": {
                    "actions": actions,
                    "before": before,
                    "after": after,
                    "before_sensitive": before_sensitive,
                    "after_sensitive": after_sensitive,
                    "after_unknown": {},
                },
            }
        ],
    }


def _rendered(data):
    config = build_config(Plan("c", data))
    text = render_tree([config], group="config", detailed=True, color=False, width=None)

    return text.rsplit("\n\n", 1)[0].split("\n")[1:], config


def test_a_marked_null_on_a_create_is_absent():
    # Red if a marked null is masked again (the blank check in
    # _Secrets._view dropped): `root_pass = <masked new data>` and
    # `data = <masked new data>` would appear, with a note each.
    lines, config = _rendered(
        _plan(
            ["create"],
            None,
            {"root_pass": None, "data": {}, "size": 1},
            False,
            {"root_pass": True, "data": True},
        )
    )

    assert lines == ["└── x_disk.a  (create)", "    └── size = 1"]
    assert config.masking == ()


def test_a_marked_secret_that_goes_to_null_is_removed():
    # Red if the null after side is masked: the line would read
    # `<masked old data> → <masked new data>`.
    lines, _ = _rendered(
        _plan(
            ["delete", "create"],
            {"root_pass": "old-secret-value-1", "size": 1},
            {"root_pass": None, "size": 2},
            {"root_pass": True},
            {"root_pass": True},
        )
    )

    assert lines == [
        "└── x_disk.a  (replace)",
        "    ├── root_pass = <masked old data>  (removed)",
        "    └── size = 1 → 2",
    ]
    assert "old-secret-value-1" not in "\n".join(lines)


def test_a_marked_null_becoming_a_secret_is_added():
    lines, _ = _rendered(
        _plan(
            ["update"],
            {"root_pass": None},
            {"root_pass": "new-secret-value-2"},
            {"root_pass": True},
            {"root_pass": True},
        )
    )

    assert lines == [
        "└── x_disk.a  (update)",
        "    └── root_pass = <masked new data>  (added)",
    ]


def test_a_marked_null_on_both_sides_shows_nothing():
    # Two masked nulls would compare equal and draw nothing too, so what
    # turns this red is the note: with the blank check in _Secrets._view
    # dropped, the null is masked and --explain-masking lists it.
    lines, config = _rendered(
        _plan(
            ["update"],
            {"root_pass": None, "size": 1},
            {"root_pass": None, "size": 2},
            {"root_pass": True},
            {"root_pass": True},
        )
    )

    assert lines == ["└── x_disk.a  (update)", "    └── size = 1 → 2"]
    assert config.masking == ()


# --- each side masked by its own marks, on real plans ----------------------

FIXTURES = Path(__file__).parent / "fixtures"


def _fixture(case: str, tool: str = "plans"):
    config = load_config(Source(case, FIXTURES / tool / f"{case}.json"))
    text = render_tree([config], group="config", detailed=True, color=False, width=None)

    return text, config


@pytest.mark.parametrize("tool", ["plans", "plans-tofu"])
def test_a_growing_list_masks_only_its_marked_passwords(tool):
    # The trigger: a list of {name, password} grows from two users to three.
    # Red if before is masked or collected under after's (or merged) marks:
    # the marks' length differs from before's list, so the whole old list
    # is masked and every name in it collected.
    text, config = _fixture("list_growth", tool)

    assert "name = harleypig.llc" in text
    assert "password = <masked new data>" in text
    assert "SENSITIVE-CANARY" not in text

    paths = {note.path[-1] for note in config.masking}
    assert paths == {"password"}

    sources = [note.source for note in config.masking if note.source]
    assert sources
    assert all(source.path[-1] == "password" for source in sources)


@pytest.mark.parametrize("tool", ["plans", "plans-tofu"])
def test_an_unrelated_resource_keyed_by_a_user_name_shows_in_clear(tool):
    # Red if a user name is collected: the key and both values would mask.
    text, _ = _fixture("list_growth", tool)

    assert (
        "└── terraform_data.zones\n    └── harleydev.com  (create)\n"
        "        └── input\n"
        "            ├── peer = harleypig.dev\n"
        "            └── zone = harleydev.com\n"
    ) in text


def _password_lines(text: str, key: str) -> list[str]:
    block = text.split(f"── {key}  (update)\n", 1)[1].split("(update)", 1)[0]

    return [line for line in block.splitlines() if "password = " in line]


PASSWORD_CHANGE = "password = <masked old data> → <masked new data>"


@pytest.mark.parametrize("tool", ["plans", "plans-tofu"])
@pytest.mark.parametrize(
    ("key", "changed"), [("none", 0), ("one", 1), ("multiple", 2), ("all", 3)]
)
def test_only_the_passwords_that_changed_are_shown(tool, key, changed):
    # The model compares the two real values where both sides mask a path,
    # and keeps only the result. Red, for none, one and multiple, if the
    # comparison is dropped (every password would show); red, for one,
    # multiple and all, if it always finds them equal (none would).
    text, _ = _fixture("password_changes", tool)
    lines = _password_lines(text, key)

    assert len(lines) == changed
    assert all(line.endswith(PASSWORD_CHANGE) for line in lines)


def test_a_renamed_element_pairs_by_index_and_shows_only_the_name():
    # Red if elements unpaired by key are not paired by index: the renamed
    # user would be removed and added whole, passwords and all.
    text, _ = _fixture("password_changes")
    block = text.split("── none  (update)\n", 1)[1].split("(update)", 1)[0]

    assert "name = b.example → b.renamed" in block
    assert "(added)" not in block
    assert "(removed)" not in block


# --- labelled elements and a module count, as Terraform emits them (#41) --


def _block(text, start, end="\n├── "):
    return text.split(start, 1)[1].split(end, 1)[0]


@pytest.mark.parametrize("tool", ["plans", "plans-tofu"])
def test_the_fixture_names_list_elements_by_label(tool):
    # Red if a real plan's labelled elements are not named, or a
    # relabelled element is removed and added rather than paired by index.
    text, _ = _fixture("labels", tool)
    block = _block(text, "── terraform_data.firewall  (update)\n")

    assert "├── - http → https\n" in block
    assert "└── - mariadb  (added)\n" in block
    assert "ports = 3306" in block
    assert "label =" not in block
    assert "- ssh" not in block


@pytest.mark.parametrize("tool", ["plans", "plans-tofu"])
def test_the_fixture_masked_labels_show_only_what_changed(tool):
    # Red if the model's equal-masks finding does not reach a list
    # element's label (`a` would be drawn, `b` would carry an arrow), or if
    # it always finds them equal (`c` would read unchanged).
    text, _ = _fixture("labels", tool)
    block = _block(text, "── terraform_data.vault_rules  (update)\n", "\n\n")

    assert block.splitlines()[:6] == [
        "    ├── input",
        "    │   ├── - <masked new data>",
        "    │   │   ├── name = b  (changed)",
        "    │   │   └── ports = 8201 → 8301",
        "    │   └── - <masked old data> → <masked new data>",
        "    │       └── name = c  (changed)",
    ]


@pytest.mark.parametrize("tool", ["plans", "plans-tofu"])
def test_the_fixture_module_count_instance_is_the_resource(tool):
    # Red if the lone resource in a module's count instance keeps a node of
    # its own under the instance. terraform_data has no top-level
    # `label`, so the instance stays `-`: no pinned provider has a
    # resource with one (tests/fixtures/README.md, `labels`).
    text, _ = _fixture("labels", tool)
    block = _block(text, "├── boot_disk\n")

    assert block.splitlines() == [
        "│   ├── -  (update)",
        "│   │   ├── input",
        "│   │   │   └── size = 10 → 20",
        "│   │   └── output = (known after apply)  (was set)",
        "│   └── -  (create)",
        "│       └── input",
        "│           ├── label = boot-b",
        "│           └── size = 20",
    ]
