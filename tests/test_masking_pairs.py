"""Masking across the two sides of a change and across configs (#35, #27).

Each test names the break that turns it red.
"""

import json

import pytest

from tfplan_view import model
from tfplan_view.model import (
    MASK_NEW,
    MASK_OLD,
    ConfigPlan,
    ListPairs,
    build_config,
    build_configs,
)
from tfplan_view.render_tree import render_tree
from tfplan_view.sources import InputError, Plan
from tfplan_view.summary import masking_lines

SECRET = "SENSITIVE-CANARY-key-0001"
OTHER = "SENSITIVE-CANARY-key-0002"


def _update(before, after, before_marks, after_marks, variables=()) -> dict:
    """One update of x_thing.a, with each named variable declared sensitive."""
    return {
        "format_version": "1.2",
        "variables": {v: {"value": v_value} for v, v_value in variables},
        "configuration": {
            "root_module": {"variables": {v: {"sensitive": True} for v, _ in variables}}
        },
        "resource_changes": [
            {
                "address": "x_thing.a",
                "mode": "managed",
                "type": "x_thing",
                "name": "a",
                "change": {
                    "actions": ["update"],
                    "before": before,
                    "after": after,
                    "before_sensitive": before_marks,
                    "after_sensitive": after_marks,
                    "after_unknown": {},
                },
            }
        ],
    }


def _one(data: dict):
    [change] = build_config(Plan("c", data)).changes
    return change


def _tree(*configs: ConfigPlan) -> str:
    return render_tree(
        list(configs), group="config", detailed=True, color=False, width=None
    )


def _secret_vars(*values):
    return [(f"v{i}", value) for i, value in enumerate(values)]


# --- 1. a masked key on both sides is one key ------------------------------


def test_an_unchanged_masked_key_pairs_with_itself():
    # Red if each side numbers its masked keys alone: the key reads as one
    # removed and another added.
    data = _update(
        {"tags": {SECRET: "same", "k": "old"}},
        {"tags": {SECRET: "same", "k": "new"}},
        {},
        {},
        _secret_vars(SECRET),
    )
    change = _one(data)

    assert change.before["tags"] == {f"{MASK_NEW}#1": "same", "k": "old"}
    assert change.after["tags"] == {f"{MASK_NEW}#1": "same", "k": "new"}

    text = _tree(build_config(Plan("c", data)))
    assert "(removed)" not in text
    assert "(added)" not in text
    assert "k = old → new" in text
    assert SECRET not in text


def test_a_changed_value_under_a_shared_masked_key_is_one_line():
    # Red if the shared key is not paired: the value shows removed + added.
    data = _update(
        {"tags": {SECRET: "one"}},
        {"tags": {SECRET: "two"}},
        {},
        {},
        _secret_vars(SECRET),
    )
    text = _tree(build_config(Plan("c", data)))

    assert f"{MASK_NEW}#1 = one → two" in text
    assert "(removed)" not in text


def test_different_masked_keys_on_each_side_never_pair():
    # Red if masked keys pair by their number or their marker rather than
    # their real values: a rename of a secret key would read as unchanged.
    data = _update(
        {"tags": {SECRET: "v"}},
        {"tags": {OTHER: "v"}},
        {},
        {},
        _secret_vars(SECRET, OTHER),
    )
    change = _one(data)

    assert change.before["tags"] == {f"{MASK_OLD}#1": "v"}
    assert change.after["tags"] == {f"{MASK_NEW}#1": "v"}

    text = _tree(build_config(Plan("c", data)))
    assert f"{MASK_OLD}#1 = v  (removed)" in text
    assert f"{MASK_NEW}#1 = v  (added)" in text


def test_a_prior_only_masked_key_is_numbered_among_the_prior_only_ones():
    # Red if a prior-only key takes a number the shared keys already use.
    data = _update(
        {"tags": {SECRET: "a", OTHER: "b"}},
        {"tags": {SECRET: "a"}},
        {},
        {},
        _secret_vars(SECRET, OTHER),
    )
    change = _one(data)

    assert change.before["tags"] == {f"{MASK_NEW}#1": "a", f"{MASK_OLD}#1": "b"}


# --- 2. the unchanged check pairs list elements as the diff does -----------


def _users(*users):
    return {"users": [{"name": n, "password": p} for n, p in users]}


def _user_marks(count):
    return {"users": [{"password": True} for _ in range(count)]}


def test_an_equal_secret_in_a_moved_element_is_left_out():
    # Red if the unchanged check compares by index: `b` moved from 0 to 1,
    # and its equal password would read old → new.
    data = _update(
        _users(("b", "pw-b-000001")),
        _users(("a", "pw-a-000001"), ("b", "pw-b-000001")),
        _user_marks(1),
        _user_marks(2),
    )
    text = _tree(build_config(Plan("c", data)))

    assert "password = <masked old data> → <masked new data>" not in text
    assert "(added)" in text


def test_a_changed_secret_in_a_moved_element_still_shows():
    # Red if a moved element's secret is always taken as equal.
    data = _update(
        _users(("b", "pw-b-000001")),
        _users(("a", "pw-a-000001"), ("b", "pw-b-000002")),
        _user_marks(1),
        _user_marks(2),
    )
    text = _tree(build_config(Plan("c", data)))

    assert "password = <masked old data> → <masked new data>" in text


def test_a_shared_masked_key_in_a_moved_element_pairs():
    # Red if a moved element's keys are named against the after element at
    # its old index.
    before = {"l": [{"name": "b", "m": {SECRET: "x"}}]}
    after = {"l": [{"name": "a", "m": {}}, {"name": "b", "m": {SECRET: "x"}}]}
    data = _update(before, after, {}, {}, _secret_vars(SECRET))

    text = _tree(build_config(Plan("c", data)))

    assert f"{MASK_OLD}#1" not in text
    assert "(removed)" not in text


def test_the_unchanged_paths_use_the_diffs_index():
    # The tree reads `unchanged` at the after side's index.
    data = _update(
        _users(("b", "pw-b-000001")),
        _users(("a", "pw-a-000001"), ("b", "pw-b-000001")),
        _user_marks(1),
        _user_marks(2),
    )

    assert _one(data).unchanged == (("users", 1, "password"),)


def test_an_unkeyed_list_records_an_equal_element_unchanged():
    # Lists the diff cannot pair by key pair an element only with an equal
    # one (#51), so an equal masked element is claimed unchanged at the
    # after side's index. Red if unkeyed lists record nothing, as before.
    data = _update(
        {"l": ["pw-same-0001"]},
        {"l": ["pw-same-0001"]},
        {"l": [True]},
        {"l": [True]},
    )

    assert _one(data).unchanged == (("l", 0),)


# --- 2b. an unkeyed list pairs equal elements by real value (#51) ----------


def _unkeyed(before, after, marks_before, marks_after):
    """An update whose `l` holds elements with no label, name or id; `x`
    changes so the resource is an update whatever `l` does."""
    return _update(
        {"l": before, "x": "old"},
        {"l": after, "x": "new"},
        {"l": marks_before},
        {"l": marks_after},
    )


def _pw(*passwords):
    return [{"user": "u", "password": p} for p in passwords]


def _pw_marks(count):
    return [{"password": True} for _ in range(count)]


def _shown(data) -> str:
    text = _tree(build_config(Plan("c", data)))
    # A bare `not in` would print the tree, secret and all, on failure.
    leaked = SECRET in text or OTHER in text
    assert not leaked, "a secret reached the tree"
    return text


def test_an_unchanged_masked_element_in_an_unkeyed_list_is_left_out():
    # Red if unkeyed elements are compared only as masked: the before side
    # reads <masked old data> and the after side <masked new data>, so the
    # unchanged element shows as one removed and one added.
    data = _unkeyed(_pw(SECRET), _pw(SECRET), _pw_marks(1), _pw_marks(1))
    text = _shown(data)

    assert "(removed)" not in text
    assert "(added)" not in text
    assert "x = old → new" in text


def test_an_unchanged_masked_scalar_element_is_left_out():
    # Red if a wholly masked element of an unkeyed list is not compared.
    data = _unkeyed([SECRET], [SECRET], [True], [True])
    text = _shown(data)

    assert "(removed)" not in text
    assert "(added)" not in text


def test_a_moved_unchanged_masked_element_is_left_out():
    # Red if unkeyed elements pair by index: the two swapped places.
    data = _unkeyed(_pw(SECRET, OTHER), _pw(OTHER, SECRET), _pw_marks(2), _pw_marks(2))
    text = _shown(data)

    assert "(removed)" not in text
    assert "(added)" not in text


def test_a_changed_masked_element_in_an_unkeyed_list_still_shows():
    # Red if any masked element is taken as unchanged.
    data = _unkeyed(_pw(SECRET), _pw(OTHER), _pw_marks(1), _pw_marks(1))
    text = _shown(data)

    assert "(removed)" in text
    assert "(added)" in text
    assert _one(data).unchanged == ()


def test_equal_masked_elements_pair_one_for_one():
    # Red if an element is kept whenever any equal element exists on the
    # other side: two before copies would both pair with one after copy,
    # and the copy that went would not show.
    data = _unkeyed(_pw(SECRET, SECRET), _pw(SECRET), _pw_marks(2), _pw_marks(1))
    text = _shown(data)

    assert text.count("(removed)") == 1
    assert "(added)" not in text


def test_one_kept_and_one_changed_masked_element():
    # Red if a changed element is paired with the unchanged one's twin.
    data = _unkeyed(
        _pw(SECRET, OTHER), _pw(SECRET, "pw-new-000001"), _pw_marks(2), _pw_marks(2)
    )
    text = _shown(data)

    assert text.count("(removed)") == 1
    assert text.count("(added)") == 1
    leaked = "pw-new-000001" in text
    assert not leaked, "a secret reached the tree"


def test_an_equal_masked_element_with_an_unknown_part_still_shows():
    # Red if the pairing reads only the known values: the element's `arn`
    # becomes known after apply, so it changes.
    data = _unkeyed(
        [{"password": SECRET, "arn": None}],
        [{"password": SECRET, "arn": None}],
        _pw_marks(1),
        _pw_marks(1),
    )
    data["resource_changes"][0]["change"]["after_unknown"] = {"l": [{"arn": True}]}

    assert _one(data).unchanged == (("l", 0, "password"),)

    text = _shown(data)
    assert "(known after apply)" in text


def test_a_kept_element_pairs_with_a_twin_of_the_same_type():
    # Red if the tree compares unmasked leaves with ==, where 1 == true:
    # it would keep the `f = 1` element and show `f = true` removed.
    data = _unkeyed(
        [{"password": SECRET, "f": 1}, {"password": SECRET, "f": True}],
        [{"password": SECRET, "f": True}],
        _pw_marks(2),
        _pw_marks(1),
    )
    text = _shown(data)

    assert text.count("(removed)") == 1
    assert "f = 1" in text
    assert "f = true" not in text


def test_an_unkeyed_pairing_keeps_no_secret():
    data = _unkeyed(_pw(SECRET, OTHER), _pw(OTHER, SECRET), _pw_marks(2), _pw_marks(2))
    dumped = build_config(Plan("c", data)).model_dump_json()
    leaked = SECRET in dumped or OTHER in dumped

    assert not leaked, "a secret reached the model"


# --- 2c. plain duplicates in an unkeyed list pair one for one (#60) ---------


def test_a_dropped_plain_duplicate_shows_removed():
    # Red if a before element is kept whenever an equal after element
    # exists: both copies match the one after copy, and the removal hides.
    text = _shown(_unkeyed(["a", "a"], ["a"], [], []))

    assert text.count("(removed)") == 1
    assert "(added)" not in text


def test_an_added_plain_duplicate_shows_added():
    # Red if an after element is kept whenever an equal before element
    # exists: the new copy hides.
    text = _shown(_unkeyed(["a"], ["a", "a"], [], []))

    assert text.count("(added)") == 1
    assert "(removed)" not in text


def test_an_unchanged_list_with_plain_duplicates_shows_nothing():
    # Red if pairing leaves an equal copy unpaired: an unchanged list would
    # show a copy removed and another added.
    text = _shown(_unkeyed(["a", "b", "a"], ["a", "b", "a"], [], []))

    assert "(removed)" not in text
    assert "(added)" not in text


def test_a_moved_plain_duplicate_list_shows_only_the_dropped_copy():
    # Red if equal elements pair by index rather than by value.
    text = _shown(_unkeyed(["a", "a", "b"], ["b", "a"], [], []))

    assert text.count("(removed)") == 1
    assert "(added)" not in text


# --- 2d. the model's pairing is the tree's (#61) ---------------------------


def test_the_model_records_each_unchanged_pair_by_index():
    # Red if the model leaves the tree to work out the pairs: no record.
    data = _unkeyed(_pw(SECRET, OTHER), _pw(OTHER, SECRET), _pw_marks(2), _pw_marks(2))

    assert _one(data).list_pairs == (ListPairs(path=("l",), pairs=((0, 1), (1, 0))),)


@pytest.mark.parametrize(("old", "new"), [(1, True), (0, False), (1, 1.0)])
def test_a_plain_element_pairs_only_with_one_of_its_own_type(old, new):
    # Red if plain elements pair by ==, where 1 == true and 1 == 1.0: the
    # swap would show nothing.
    text = _shown(_unkeyed([old], [new], [], []))

    assert text.count("(removed)") == 1
    assert text.count("(added)") == 1


def test_an_equal_plain_element_with_an_unknown_part_still_shows():
    # Red if a plain element pairs by its known parts alone: `b` becomes
    # known after apply, so the element changes.
    data = _unkeyed([{"a": "x"}], [{"a": "x"}], [], [])
    data["resource_changes"][0]["change"]["after_unknown"] = {"l": [{"b": True}]}
    text = _shown(data)

    assert "(known after apply)" in text
    assert text.count("(removed)") == 1
    assert _one(data).list_pairs == ()


def test_a_list_pairing_record_keeps_no_secret():
    # Red if the record carries a value rather than indexes.
    data = _unkeyed(_pw(SECRET, OTHER), _pw(OTHER, SECRET), _pw_marks(2), _pw_marks(2))
    records = _one(data).list_pairs
    assert records is not None and len(records) == 1
    record = records[0]
    dumped = record.model_dump_json()
    leaked = SECRET in dumped or OTHER in dumped

    assert not leaked, "a secret reached the pairing record"
    assert all(isinstance(n, int) for pair in record.pairs for n in pair)


# --- 3. all-false marks of another length mask nothing ---------------------


def test_all_false_marks_of_another_length_mask_nothing():
    # Red if a length mismatch masks the list whatever its marks say.
    data = _update(None, {"l": ["shown", "tail"]}, False, {"l": [False]})
    data["resource_changes"][0]["change"]["actions"] = ["create"]

    assert _one(data).after == {"l": ["shown", "tail"]}


def test_a_mismatch_with_a_true_mark_still_masks_and_collects():
    data = _update(
        None,
        {"l": ["shown", "tail-value-01"], "o": "tail-value-01"},
        False,
        {"l": [False, False, True]},
    )
    data["resource_changes"][0]["change"]["actions"] = ["create"]

    assert _one(data).after == {"l": MASK_NEW, "o": MASK_NEW}


# --- 5. secrets are collected across every config of a run -----------------


def _created(attrs, marks) -> dict:
    data = _update(None, attrs, False, marks)
    data["resource_changes"][0]["change"]["actions"] = ["create"]
    return data


def test_a_secret_is_masked_in_every_config_of_a_run():
    # Red if masking is per config: b holds a's secret unmarked.
    a = _created({"pw": SECRET}, {"pw": True})
    b = _created({"copy": SECRET, "url": f"https://u:{SECRET}@h/"}, {})

    configs = build_configs([Plan("a", a), Plan("b", b)])

    assert configs[1].changes[0].after == {"copy": MASK_NEW, "url": MASK_NEW}
    assert all(SECRET not in c.model_dump_json() for c in configs)


def test_a_cross_config_note_names_the_config_it_came_from():
    a = _created({"pw": SECRET}, {"pw": True})
    b = _created({"copy": SECRET}, {})
    configs = build_configs([Plan("a", a), Plan("b", b)])

    [note] = configs[1].masking
    assert note.source is not None
    assert note.source.config == "a"
    assert note.source.item == "x_thing.a"

    lines = masking_lines(configs)
    assert "  b: x_thing.a value copy: exact, collected from a: x_thing.a after.pw" in (
        lines
    )


def test_a_same_config_note_names_no_config():
    [config] = build_configs(
        [Plan("a", _created({"pw": SECRET, "c": SECRET}, {"pw": True}))]
    )

    assert all(n.source is None or n.source.config is None for n in config.masking)


def test_a_failed_configs_plan_contributes_no_secrets_it_does_not_have():
    configs = build_configs([Plan("f", None), Plan("b", _created({"x": "y"}, {}))])

    assert configs[0].failed
    assert configs[1].changes[0].after == {"x": "y"}


def test_an_errored_plans_secrets_are_still_collected():
    # Red if an errored config's values are skipped: its secret, copied
    # into another config, would show there.
    errored = _created({"pw": SECRET}, {"pw": True})
    errored["errored"] = True
    b = _created({"copy": SECRET}, {})

    configs = build_configs([Plan("e", errored), Plan("b", b)])

    assert configs[0].failed
    assert configs[1].changes[0].after == {"copy": MASK_NEW}


def test_an_empty_secret_masks_nothing_in_another_config():
    a = _created({"pw": ""}, {"pw": True})
    b = _created({"copy": ""}, {})

    configs = build_configs([Plan("a", a), Plan("b", b)])

    assert configs[1].changes[0].after == {"copy": ""}
    assert configs[1].masking == ()


# --- 6. input errors in words, never values --------------------------------


@pytest.mark.parametrize(
    ("bad", "words"),
    [
        ({"address": 7}, "expected a string"),
        ({"change": {"actions": "update"}}, "expected a list"),
        ({"mode": None}, "expected a string"),
    ],
)
def test_an_input_error_says_what_was_expected_in_words(bad, words):
    data = _created({"x": "y"}, {})
    entry = data["resource_changes"][0]
    for key, value in bad.items():
        entry[key] = value

    with pytest.raises(InputError) as caught:
        build_config(Plan("c", data))

    message = str(caught.value)
    assert message.startswith("c: invalid plan JSON in resource_changes[0]: ")
    assert words in message


def test_a_missing_field_says_so():
    data = _created({"x": "y"}, {})
    del data["resource_changes"][0]["type"]

    with pytest.raises(InputError, match=r"a required field is missing"):
        build_config(Plan("c", data))


def test_an_input_error_holds_no_value_from_the_plan():
    data = _created({"x": "y"}, {})
    data["resource_changes"][0]["name"] = ["SENSITIVE-CANARY-in-error"]

    with pytest.raises(InputError) as caught:
        build_config(Plan("c", data))

    assert "SENSITIVE-CANARY" not in str(caught.value)


def test_an_unknown_error_type_falls_back_to_its_name():
    assert model._error_words("some_new_type") == "some_new_type"


def test_a_secret_never_reaches_the_rendered_tree():
    data = _update(
        {"tags": {SECRET: "x"}, "pw": SECRET},
        {"tags": {SECRET: "y"}, "pw": SECRET},
        {"pw": True},
        {"pw": True},
    )
    text = _tree(build_config(Plan("c", data)))

    assert SECRET not in text
    assert SECRET not in json.dumps(
        build_config(Plan("c", data)).model_dump(), default=str
    )
