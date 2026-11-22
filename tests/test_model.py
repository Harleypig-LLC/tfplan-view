import copy
import json
from pathlib import Path

import pytest

from tfplan_view import model
from tfplan_view.model import (
    MASK,
    Action,
    ConfigPlan,
    Masked,
    build_config,
    load_config,
    parse_module_path,
)
from tfplan_view.sources import InputError, Plan, Source

FIXTURES = Path(__file__).parent / "fixtures"
TOOLS = ("plans", "plans-tofu")
CASES = sorted(p.stem for p in (FIXTURES / "plans").glob("*.json"))
CANARY = "SENSITIVE-CANARY"


def raw(case: str, tool: str = "plans") -> dict:
    return json.loads((FIXTURES / tool / f"{case}.json").read_text(encoding="utf-8"))


def built(case: str, tool: str = "plans", data: dict | None = None) -> ConfigPlan:
    return build_config(Plan(case, raw(case, tool) if data is None else data))


def by_address(config: ConfigPlan) -> dict:
    return {change.address.full: change for change in config.changes}


def serialised(config: ConfigPlan) -> str:
    """Every form a renderer could reach: repr and both Pydantic dumps of
    the config and of every model inside it."""
    models = [config, *config.changes, *config.outputs]
    models += [change.address for change in config.changes]

    return "".join(
        repr(m) + json.dumps(m.model_dump(), default=str) + m.model_dump_json()
        for m in models
    )


def test_every_case_has_both_tools():
    assert CASES
    assert sorted(p.stem for p in (FIXTURES / "plans-tofu").glob("*.json")) == CASES


# --- actions ---------------------------------------------------------------


@pytest.mark.parametrize("tool", TOOLS)
def test_every_action_is_detected(tool):
    changes = by_address(built("every_action", tool))

    assert {address: c.action for address, c in changes.items()} == {
        "terraform_data.created": Action.CREATE,
        "terraform_data.updated": Action.UPDATE,
        "terraform_data.destroyed": Action.DELETE,
        "terraform_data.replaced": Action.REPLACE,
        "terraform_data.replaced_cbd": Action.REPLACE,
        "local_file.replaced_file": Action.REPLACE,
        "terraform_data.renamed_new": Action.MOVE,
    }


@pytest.mark.parametrize("tool", TOOLS)
def test_replace_keeps_its_order(tool):
    changes = by_address(built("every_action", tool))

    assert not changes["terraform_data.replaced"].create_before_destroy
    assert not changes["local_file.replaced_file"].create_before_destroy
    assert changes["terraform_data.replaced_cbd"].create_before_destroy
    assert not any(
        c.create_before_destroy for c in changes.values() if c.action != "replace"
    )


@pytest.mark.parametrize("tool", TOOLS)
def test_move_carries_its_previous_address(tool):
    move = by_address(built("every_action", tool))["terraform_data.renamed_new"]

    assert move.previous_address == "terraform_data.renamed_old"
    assert move.changed == ()


@pytest.mark.parametrize("tool", TOOLS)
def test_no_op_and_read_are_dropped(tool):
    changes = by_address(built("every_action", tool))

    assert "terraform_data.unchanged" not in changes
    assert "data.local_file.read" not in changes


@pytest.mark.parametrize("tool", TOOLS)
def test_a_plan_with_no_changes_is_clean(tool):
    config = built("no_changes", tool)

    assert config.clean
    assert not config.failed
    assert config.changes == ()


def test_a_plan_with_changes_is_not_clean():
    assert not built("every_action").clean


def test_a_failed_config_is_failed_not_clean():
    config = build_config(Plan("servers", None))

    assert config.failed
    assert not config.clean


def test_load_config_reads_a_source():
    path = FIXTURES / "plans" / "no_changes.json"

    assert load_config(Source("x", path)).clean
    assert load_config(Source("x", None)).failed


# --- addresses -------------------------------------------------------------


@pytest.mark.parametrize("tool", TOOLS)
def test_module_for_each_and_count_addresses_parse(tool):
    changes = by_address(built("modules", tool))

    deep = changes['module.hosts["b.example"].module.disks.terraform_data.disk[1]']
    assert deep.address.module == (("hosts", "b.example"), ("disks", None))
    assert deep.address.mode == "managed"
    assert deep.address.type == deep.resource_type == "terraform_data"
    assert deep.address.name == "disk"
    assert deep.address.index == 1

    worker = changes["terraform_data.worker[2]"]
    assert worker.address.module == ()
    assert worker.address.index == 2
    assert worker.action == Action.DELETE

    instance = changes['module.hosts["a.example"].terraform_data.instance']
    assert instance.address.module == (("hosts", "a.example"),)
    assert instance.address.index is None
    assert instance.action == Action.UPDATE

    # No-ops inside modules are dropped like any other.
    assert 'module.hosts["a.example"].terraform_data.boot_disk' not in changes
    assert "terraform_data.worker[0]" not in changes


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (None, ()),
        ("", ()),
        ("module.a", (("a", None),)),
        ("module.a[0].module.b", (("a", 0), ("b", None))),
        ('module.a["x.y"]', (("a", "x.y"),)),
        ('module.a["q\\"]."].module.b-c["k"]', (("a", 'q"].'), ("b-c", "k"))),
    ],
)
def test_parse_module_path(text, expected):
    assert parse_module_path(text) == expected


@pytest.mark.parametrize(
    "text",
    ["a", "module.", "module.a.", "module.a[", 'module.a["x"', "module.a[1.5]"],
)
def test_parse_module_path_rejects_malformed(text):
    with pytest.raises(ValueError):
        parse_module_path(text)


# --- changed attributes and unknowns ---------------------------------------


@pytest.mark.parametrize("tool", TOOLS)
def test_changed_attribute_names(tool):
    every = by_address(built("every_action", tool))
    unknown = by_address(built("empty_unknown", tool))

    assert "input" in every["terraform_data.updated"].changed
    assert "triggers_replace" in every["terraform_data.replaced"].changed
    assert every["terraform_data.created"].changed == ()
    assert every["terraform_data.destroyed"].changed == ()

    # Empties that stay empty are not changes; the known value is.
    empties = unknown["terraform_data.empties_updated"]
    assert "input" in empties.changed
    assert "id" not in empties.changed
    assert "store" not in empties.changed


@pytest.mark.parametrize("tool", TOOLS)
def test_unknown_after_values_are_flagged(tool):
    changes = by_address(built("empty_unknown", tool))

    becomes = changes["terraform_data.becomes_unknown"]
    assert becomes.after_unknown["input"] is True
    assert "input" not in becomes.after
    assert "input" in becomes.changed

    created = changes["terraform_data.created"]
    assert created.after_unknown["id"] is True


@pytest.mark.parametrize("tool", TOOLS)
def test_output_changes_are_modelled(tool):
    outputs = {o.name: o for o in built("empty_unknown", tool).outputs}

    assert outputs["empty_out"].action == Action.CREATE
    assert outputs["empty_out"].after == []
    assert outputs["unknown_out"].after_unknown is True
    assert not outputs["unknown_out"].sensitive


# --- Terraform and OpenTofu agree ------------------------------------------

# Terraform's terraform_data has a `store` attribute OpenTofu's lacks.
TOOL_ONLY_ATTRIBUTES = {"store"}


def _without_tool_only(value):
    if isinstance(value, dict):
        return {
            k: _without_tool_only(v)
            for k, v in value.items()
            if k not in TOOL_ONLY_ATTRIBUTES
        }

    return value


def _comparable(config: ConfigPlan) -> ConfigPlan:
    changes = tuple(
        c.model_copy(
            update={
                "before": _without_tool_only(c.before),
                "after": _without_tool_only(c.after),
                "after_unknown": _without_tool_only(c.after_unknown),
            }
        )
        for c in config.changes
    )

    return config.model_copy(update={"changes": changes})


@pytest.mark.parametrize("case", CASES)
def test_terraform_and_opentofu_models_are_equal(case):
    terraform = _comparable(built(case, "plans"))
    tofu = _comparable(built(case, "plans-tofu"))

    assert terraform == tofu


# --- before values: update and replace only, masked by both sides --------


@pytest.mark.parametrize("tool", TOOLS)
def test_only_an_update_or_replace_keeps_a_before_value(tool):
    # Red if before is kept for every action, or dropped for an update.
    changes = by_address(built("every_action", tool))

    assert changes["terraform_data.updated"].before["input"] == "v1"
    assert changes["terraform_data.replaced"].before is not None
    assert changes["terraform_data.created"].before is None
    assert changes["terraform_data.destroyed"].before is None


@pytest.mark.parametrize("tool", TOOLS)
def test_a_secret_whose_before_mark_was_lost_is_masked_by_the_after_mark(tool):
    # Canaries 1, 2, 3 sit in before values whose before marks are gone; the
    # after marks still cover the paths. Red if before is masked by its own
    # marks only (no merge_marks), or not collected under the merged marks.
    data = copy.deepcopy(raw("sensitive", tool))
    data["variables"] = {}

    for entry in data["resource_changes"]:
        entry["change"]["before_sensitive"] = False

    for change in data["output_changes"].values():
        change["before_sensitive"] = False

    text = serialised(built("sensitive", tool, data))

    for n in (1, 2, 3):
        assert f"{CANARY}-{n}" in json.dumps(data)
        assert f"{CANARY}-{n}" not in text


@pytest.mark.parametrize("tool", TOOLS)
def test_a_deleted_resource_has_no_before_value_to_leak(tool):
    # Canary 7 is only in a deleted resource's before. With every mark and
    # variable gone nothing knows it is a secret, so only not keeping a
    # delete's before keeps it out. Red if before is kept for a delete.
    data = _strip_marks(raw("sensitive", tool))
    data["variables"] = {}

    assert f"{CANARY}-7" in json.dumps(data)
    assert f"{CANARY}-7" not in serialised(built("sensitive", tool, data))


def _rotated_plan() -> dict:
    """An update rotating a marked password, whose old value is copied,
    unmarked, into another resource's after and into an output."""
    return {
        "format_version": "1.2",
        "configuration": {"root_module": {}},
        "resource_changes": [
            {
                "address": "x_user.a",
                "mode": "managed",
                "type": "x_user",
                "name": "a",
                "change": {
                    "actions": ["update"],
                    "before": {"password": "old-rotated-secret-1"},
                    "after": {"password": "new-secret-value-2"},
                    "before_sensitive": {"password": True},
                    "after_sensitive": {"password": True},
                    "after_unknown": {},
                },
            },
            {
                "address": "x_note.b",
                "mode": "managed",
                "type": "x_note",
                "name": "b",
                "change": {
                    "actions": ["create"],
                    "before": None,
                    "after": {"text": "old-rotated-secret-1"},
                    "before_sensitive": False,
                    "after_sensitive": {},
                    "after_unknown": {},
                },
            },
        ],
        "output_changes": {
            "copy": {
                "actions": ["update"],
                "before": "old-rotated-secret-1",
                "after": "unrelated",
                "before_sensitive": False,
                "after_sensitive": False,
                "after_unknown": False,
            }
        },
    }


def test_a_before_only_secret_is_masked_where_it_is_copied():
    # Red if the before side's masked values are not collected.
    config = build_config(Plan("x", _rotated_plan()))
    text = serialised(config)

    assert "old-rotated-secret-1" not in text
    changes = by_address(config)
    assert changes["x_user.a"].before == {"password": model.MASKED}
    assert changes["x_note.b"].after == {"text": model.MASKED}
    assert config.outputs[0].before == model.MASKED


def test_a_place_masked_on_both_sides_is_noted_once():
    # Red if the before view notes a place the after view already noted.
    config = build_config(Plan("x", _rotated_plan()))
    password = [
        n for n in config.masking if n.item == "x_user.a" and n.path == ("password",)
    ]

    assert len(password) == 1


def test_a_place_only_the_before_side_masks_is_noted():
    # The output's before is masked by value; its after is not masked.
    config = build_config(Plan("x", _rotated_plan()))
    notes = [n for n in config.masking if n.item == "output.copy"]

    assert [(n.part, n.rule) for n in notes] == [("value", model.Rule.EXACT)]


def test_merge_marks_masks_what_either_side_marks():
    assert model.merge_marks({"a": True}, {"b": True}) == {"a": True, "b": True}
    assert model.merge_marks([{}, {"x": True}], [{"y": True}, {}]) == [
        {"y": True},
        {"x": True},
    ]
    # Different lengths: a side with no mark yields; two marked sides mask all.
    assert model.merge_marks([{}], [{}, {"x": True}]) == [{}, {"x": True}]
    assert model.merge_marks([{"x": True}], [{}, {}]) == [{"x": True}]
    assert model.merge_marks([{"x": True}], [{}, {"x": True}]) is True
    assert model.merge_marks(False, None) is False


def test_replace_paths_are_kept_and_cut_at_a_masked_key():
    data = _synthetic({"image": "img", "m": {"k": 1}}, {}, actions=("delete", "create"))
    change = data["resource_changes"][0]["change"]
    change["before"] = {"image": "old", "m": {"secret-key-name-1": 1}}
    change["before_sensitive"] = {}
    change["replace_paths"] = [["image"], ["m", "secret-key-name-1"]]
    data["variables"] = {"v": {"value": "secret-key-name-1"}}
    data["configuration"]["root_module"] = {"variables": {"v": {"sensitive": True}}}

    # Red if a masked key's text survives in replace_paths, or if the path
    # is dropped instead of cut.
    replaced = _change(data)

    assert replaced.replace_paths == (("image",), ("m",))
    assert "secret-key-name-1" not in serialised(build_config(Plan("x", data)))


def test_a_deleted_output_carries_no_value():
    data = _synthetic({}, {})
    data["output_changes"] = {
        "gone": {
            "actions": ["delete"],
            "before": "deleted-output-value",
            "after": None,
            "before_sensitive": False,
            "after_sensitive": False,
            "after_unknown": False,
        }
    }

    config = build_config(Plan("x", data))

    [output] = config.outputs
    assert output.action == Action.DELETE
    assert output.after is None
    assert "deleted-output-value" not in serialised(config)


# --- masking ---------------------------------------------------------------


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("case", CASES)
def test_no_canary_survives_in_any_model(case, tool):
    # Positive control: the raw sensitive fixture really holds the canaries.
    if case == "sensitive":
        assert CANARY in json.dumps(raw(case, tool))

    assert CANARY not in serialised(built(case, tool))


def _marked_values(value, marks):
    """Every value the model holds at a path the plan marks sensitive."""
    if marks is True:
        yield value

    elif isinstance(marks, dict) and isinstance(value, dict):
        for key, sub in marks.items():
            if key in value:
                yield from _marked_values(value[key], sub)

    elif isinstance(marks, list) and isinstance(value, list):
        for item, sub in zip(value, marks, strict=False):
            yield from _marked_values(item, sub)


@pytest.mark.parametrize("tool", TOOLS)
def test_by_mark_masks_every_marked_path(tool, monkeypatch):
    # The by-value rule off, so this sees the by-mark rule alone.
    monkeypatch.setattr(model._Secrets, "matches", lambda self, leaf: False)

    data = raw("sensitive", tool)
    config = built("sensitive", tool, data)
    changes = by_address(config)

    seen = 0

    for entry in data["resource_changes"]:
        change = changes[entry["address"]]
        marked = list(_marked_values(change.after, entry["change"]["after_sensitive"]))
        seen += len(marked)
        assert marked == [MASK] * len(marked), entry["address"]

    # One marked after path per after-side canary (4, 5, 6, 8): a walk that
    # read nothing would pass the loop above.
    assert seen == 4

    [output] = config.outputs
    assert output.sensitive
    assert output.after == MASK


def _with_known_copies(data: dict) -> dict:
    """The fixture with each prior ``output`` copied, unmarked, into after.

    That is what a provider's known computed copy of a sensitive input looks
    like; the fixture's own copies are unknown on the after side.
    """
    data = copy.deepcopy(data)

    for entry in data["resource_changes"]:
        change = entry["change"]

        if change["after"] and change["before"] and "output" in change["before"]:
            change["after"]["output"] = change["before"]["output"]
            change["after"]["copy"] = change["after"].get("input")
            change["after_unknown"].pop("output", None)

            # Marks the same shape as the copy and marking nothing in it.
            if isinstance(change["after_sensitive"], dict):
                change["after_sensitive"]["output"] = change["before_sensitive"].get(
                    "output", {}
                )

    return data


@pytest.mark.parametrize("tool", TOOLS)
def test_by_value_masks_unmarked_copies(tool):
    data = _with_known_copies(raw("sensitive", tool))
    config = built("sensitive", tool, data)
    changes = by_address(config)

    # Positive control: the copies are in after, under no mark.
    assert CANARY in json.dumps(
        [e["change"]["after"] for e in data["resource_changes"]]
    )

    assert CANARY not in serialised(config)

    # The unmarked copies themselves, which only this rule reaches.
    assert changes["terraform_data.top"].after["copy"] == MASK
    assert changes["terraform_data.in_map"].after["copy"]["secret"] == MASK
    assert changes["terraform_data.in_list"].after["copy"][0]["token"] == MASK
    assert changes["terraform_data.in_map"].after["copy"]["plain"] == (
        "visible-map-value"
    )

    # Prior-side canaries copied forward are masked too, seeded by their
    # before mark.
    assert changes["terraform_data.top"].after["output"] == MASK


def _strip_marks(data: dict) -> dict:
    data = copy.deepcopy(data)

    for entry in data["resource_changes"]:
        entry["change"]["before_sensitive"] = False
        entry["change"]["after_sensitive"] = False

    for change in data.get("output_changes", {}).values():
        change["before_sensitive"] = change["after_sensitive"] = False

    for decl in data["configuration"]["root_module"].get("outputs", {}).values():
        decl["sensitive"] = False

    return data


@pytest.mark.parametrize("tool", TOOLS)
def test_by_value_from_sensitive_variables(tool):
    # With every mark gone, the variables' declarations are the only source.
    data = _strip_marks(raw("sensitive", tool))
    text = serialised(built("sensitive", tool, data))

    # Positive control: the plan's after side still holds them.
    after = json.dumps([e["change"]["after"] for e in data["resource_changes"]])

    for n in (4, 5, 6, 8):
        assert f"{CANARY}-{n}" in after
        assert f"{CANARY}-{n}" not in text


@pytest.mark.parametrize("tool", TOOLS)
def test_declared_sensitive_output_is_masked_without_change_marks(tool):
    data = raw("sensitive", tool)
    data["variables"] = {}

    for change in data["output_changes"].values():
        change["before_sensitive"] = change["after_sensitive"] = False

    [output] = built("sensitive", tool, data).outputs

    assert output.sensitive
    assert output.after == MASK


def _synthetic(
    after,
    after_sensitive,
    variables=None,
    after_unknown=None,
    actions=("create",),
) -> dict:
    return {
        "format_version": "1.2",
        "variables": variables or {},
        "configuration": {"root_module": {}},
        "resource_changes": [
            {
                "address": "x_thing.a",
                "mode": "managed",
                "type": "x_thing",
                "name": "a",
                "change": {
                    "actions": list(actions),
                    "before": None,
                    "after": after,
                    "before_sensitive": False,
                    "after_sensitive": after_sensitive,
                    "after_unknown": {} if after_unknown is None else after_unknown,
                },
            }
        ],
    }


def _change(data: dict):
    [change] = build_config(Plan("x", data)).changes
    return change


def _after(data: dict):
    return _change(data).after


def test_by_value_masks_a_string_containing_a_long_secret():
    after = _after(
        _synthetic(
            {"pw": "hunter22", "url": "https://u:hunter22@host/", "x": "plain"},
            {"pw": True},
        )
    )

    assert after == {"pw": MASK, "url": MASK, "x": "plain"}


def test_a_short_password_inside_a_connection_string_is_masked():
    secret = "SENSITIVE-CANARY-Pa55w0rd!xyz"[-12:]
    dsn = f"postgres://app:{secret}@db/app"
    after = _after(_synthetic({"pw": secret, "dsn": dsn}, {"pw": True}))

    assert after == {"pw": MASK, "dsn": MASK}


def test_a_lower_case_passphrase_inside_a_command_is_masked():
    secret = "correcthorsebatterystaple"
    command = f"mysql --password={secret} -e 'select 1'"
    after = _after(_synthetic({"pw": secret, "cmd": command}, {"pw": True}))

    assert len(secret) == 25 and not model.secret_shaped(secret)
    assert after == {"pw": MASK, "cmd": MASK}


def test_a_plain_name_under_sixteen_characters_masks_equal_leaves_only():
    after = _after(
        _synthetic(
            {
                "host": "harleydev.com",
                "copy": "harleydev.com",
                "url": "https://harleydev.com/",
            },
            {"host": True},
        )
    )

    assert after == {"host": MASK, "copy": MASK, "url": "https://harleydev.com/"}


def test_a_plain_name_of_sixteen_characters_masks_strings_containing_it():
    name = "us-central.linodeobjects.com"
    after = _after(
        _synthetic(
            {"host": name, "copy": name, "url": f"https://{name}/bucket"},
            {"host": True},
        )
    )

    assert after == {"host": MASK, "copy": MASK, "url": MASK}


def test_a_short_secret_masks_whole_leaves_only():
    after = _after(
        _synthetic({"pin": "4821", "a": "4821", "b": "x4821x"}, {"pin": True})
    )

    assert after == {"pin": MASK, "a": MASK, "b": "x4821x"}


def test_a_sensitive_number_matches_by_value_whatever_its_spelling():
    after = _after(
        _synthetic(
            {"n": 8080.0, "i": 8080, "s": "8080", "f": "8080.0", "o": 8081},
            {"n": True},
        )
    )

    assert after == {"n": MASK, "i": MASK, "s": MASK, "f": MASK, "o": 8081}


def test_a_long_sensitive_number_masks_strings_containing_it():
    after = _after(_synthetic({"n": 123456, "t": "id-123456"}, {"n": True}))

    assert after == {"n": MASK, "t": MASK}


def test_a_sensitive_number_under_six_digits_masks_equal_values_only():
    after = _after(_synthetic({"n": 12345, "o": "12345", "t": "id-12345"}, {"n": True}))

    assert after == {"n": MASK, "o": MASK, "t": "id-12345"}


def test_a_sensitive_number_under_three_digits_is_not_collected():
    after = _after(_synthetic({"n": 42, "o": 42, "s": "42"}, {"n": True}))

    assert after == {"n": MASK, "o": 42, "s": "42"}


def test_a_sensitive_bool_is_masked_by_mark_only():
    after = _after(_synthetic({"b": True, "o": True, "s": "true"}, {"b": True}))

    assert after == {"b": MASK, "o": True, "s": "true"}


def test_a_secret_spelling_a_bool_does_not_mask_bools():
    after = _after(_synthetic({"s": "True", "b": True, "t": "True"}, {"s": True}))

    assert after == {"s": MASK, "b": True, "t": MASK}


def test_null_and_empty_secrets_mask_nothing_else():
    # A marked empty value has nothing to hide, so it stays empty rather
    # than the mask, and no other value is masked by it. Red if the blank
    # check in _Secrets._view is dropped: a and b would be MASK.
    after = _after(
        _synthetic({"a": "", "b": None, "c": "", "d": None}, {"a": True, "b": True})
    )

    assert after == {"a": "", "b": None, "c": "", "d": None}


def test_a_marked_container_of_empties_keeps_none_of_its_keys():
    # Red if a blank container is returned as it is: its key would reach
    # the model, unmasked.
    data = _synthetic({"m": {"secret-key-name-9": None, "k": [""]}}, {"m": True})
    config = build_config(Plan("x", data))

    assert config.changes[0].after == {"m": {}}
    assert "secret-key-name-9" not in serialised(config)
    assert config.masking == ()


def test_by_value_masks_map_keys():
    after = _after(
        _synthetic(
            {"pw": "topsecret", "tags": {"topsecret": "v", "k": "v"}}, {"pw": True}
        )
    )

    assert after == {"pw": MASK, "tags": {f"{MASK}#1": "v", "k": "v"}}


def test_two_masked_keys_stay_distinct_in_after_and_after_unknown():
    change = _change(
        _synthetic(
            {
                "a": "alpha-secret-0001",
                "b": "bravo-secret-0002",
                "m": {"x-bravo-secret-0002": "known", "x-alpha-secret-0001": "known"},
            },
            {"a": True, "b": True},
            after_unknown={
                "m": {"x-alpha-secret-0001": False, "x-bravo-secret-0002": True}
            },
        )
    )

    assert change.after["m"] == {f"{MASK}#1": "known", f"{MASK}#2": "known"}
    assert change.after_unknown["m"] == {f"{MASK}#1": False, f"{MASK}#2": True}


def test_list_marks_shorter_than_the_list_mask_it_whole():
    change = _change(
        _synthetic(
            {"l": ["shown", "unmarked-tail"], "o": "unmarked-tail"}, {"l": [False]}
        )
    )

    assert change.after["l"] == MASK

    # Its elements were collected as well, so their copies are masked.
    assert change.after["o"] == MASK


def test_after_unknown_under_a_mark_is_a_single_bool():
    change = _change(
        _synthetic(
            {"known": "v"},
            {"secret_map": True, "other": True},
            after_unknown={"secret_map": {"leaky-key": True}, "other": {"k": False}},
        )
    )

    assert change.after_unknown == {"secret_map": True, "other": False}
    assert "leaky-key" not in change.model_dump_json()


def test_after_unknown_leaves_become_bools_and_keys_are_scrubbed():
    change = _change(
        _synthetic(
            {"pw": "topsecret"},
            {"pw": True},
            after_unknown={"m": {"topsecret": "junk", "k": 1}, "l": [True, "x"]},
        )
    )

    assert change.after_unknown == {
        "m": {f"{MASK}#1": False, "k": False},
        "l": [True, False],
    }


def test_sensitive_module_variable_default_is_collected():
    data = _synthetic({"x": "default-secret"}, {})
    data["configuration"]["root_module"]["module_calls"] = {
        "m": {
            "module": {
                "variables": {"p": {"sensitive": True, "default": "default-secret"}}
            }
        }
    }

    assert _after(data) == {"x": MASK}


def test_marks_that_disagree_with_the_value_mask_it_whole():
    assert _after(_synthetic({"v": "plain-value"}, {"v": [True]})) == {"v": MASK}


def test_the_model_holds_no_reference_into_the_plan():
    data = _synthetic({"x": {"y": ["z"]}}, {})
    after = _after(data)
    data["resource_changes"][0]["change"]["after"]["x"]["y"].append("later")

    assert after == {"x": {"y": ["z"]}}


# --- invalid plans ---------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"format_version": "2.0", "resource_changes": []}, "format_version"),
        ({"format_version": 1, "resource_changes": []}, "format_version"),
        ({"format_version": "1.0", "values": {"x": "SECRET-X"}}, "not a plan"),
        (
            {"format_version": "1.2", "resource_changes": {}},
            r"invalid plan JSON in resource_changes: list_type$",
        ),
        (
            {"format_version": "1.2", "resource_changes": [{"x": "SECRET-X"}]},
            r"invalid plan JSON in resource_changes\[0\]: missing \(and 4 more\)$",
        ),
    ],
    ids=["major-2", "not-a-string", "state", "not-a-list", "entry-missing-change"],
)
def test_invalid_plans_are_input_errors(data, message):
    with pytest.raises(InputError, match=message) as info:
        build_config(Plan("servers", data))

    assert str(info.value).startswith("servers:")
    assert "SECRET-X" not in str(info.value)


def _canary_plans():
    """Malformed plans with a canary where Pydantic would echo the input."""
    good = _synthetic({"pw": "x"}, {"pw": True})

    wrong_type = copy.deepcopy(good)
    wrong_type["resource_changes"][0]["name"] = f"{CANARY}-X"
    wrong_type["resource_changes"][0]["index"] = [f"{CANARY}-X"]

    bad_actions = copy.deepcopy(good)
    bad_actions["resource_changes"][0]["change"]["actions"] = f"{CANARY}-X"

    bad_flag = copy.deepcopy(good)
    bad_flag["configuration"]["root_module"]["variables"] = {
        f"{CANARY}-KEY": {"sensitive": f"{CANARY}-X"}
    }

    bad_variable = copy.deepcopy(good)
    bad_variable["variables"] = {f"{CANARY}-KEY": f"{CANARY}-X"}

    # An output name nested two levels down, where the old location printer
    # mistook a plan key equal to a field name for that field.
    bad_output = copy.deepcopy(good)
    bad_output["output_changes"] = {f"{CANARY}-OUT": {"actions": "x"}}

    return {
        "wrong-type": wrong_type,
        "actions-not-a-list": bad_actions,
        "sensitive-not-a-bool": bad_flag,
        "variable-not-an-object": bad_variable,
        "output-key": bad_output,
    }


@pytest.mark.parametrize("case", list(_canary_plans()))
def test_a_validation_error_never_echoes_the_plan(case):
    data = _canary_plans()[case]

    # Positive control: Pydantic's default error detail carries the canary.
    with pytest.raises(model.ValidationError) as raw_error:
        model._RawPlan.model_validate(data)

    assert CANARY in repr(raw_error.value.errors())

    with pytest.raises(InputError, match="invalid plan JSON") as info:
        build_config(Plan("servers", data))

    assert CANARY not in str(info.value)
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__


def test_a_validation_error_never_prints_pydantics_message():
    # literal and enum errors interpolate the expected or given value into
    # msg; only the error type is ever printed.
    data = _synthetic({}, {})
    data["resource_changes"][0]["mode"] = 7

    with pytest.raises(InputError) as info:
        build_config(Plan("servers", data))

    assert str(info.value) == (
        "servers: invalid plan JSON in resource_changes[0]: string_type"
    )


def test_a_malformed_module_address_names_the_entry_and_chains_nothing():
    data = _synthetic({}, {})
    data["resource_changes"][0]["module_address"] = f"module.{CANARY}["

    with pytest.raises(InputError) as info:
        build_config(Plan("servers", data))

    assert str(info.value) == ("servers: resource_changes[0]: malformed module_address")
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__


def test_a_value_our_model_refuses_is_an_input_error(monkeypatch):
    # A plan value that validates as JSON but not as our model, forced here
    # because the plan side already refuses everything our models would.
    monkeypatch.setattr(model._Secrets, "view", lambda self, *a, **k: (object(), {}))

    with pytest.raises(InputError, match=r"^x: resource_changes\[0\]: cannot be"):
        build_config(Plan("x", _synthetic({"a": "b"}, {})))


def test_a_mistyped_sensitive_flag_is_refused_not_coerced():
    data = _synthetic({"x": "v"}, {})
    data["configuration"]["root_module"]["variables"] = {"v": {"sensitive": "false"}}

    with pytest.raises(InputError, match=r"in configuration: bool_type"):
        build_config(Plan("servers", data))


# --- module paths ----------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('module.a["$${x}"]', (("a", "${x}"),)),
        ('module.a["%%{x}"]', (("a", "%{x}"),)),
        ('module.a["$x%"]', (("a", "$x%"),)),
        ('module.a["\\u00e9\\U0001f600\\t"]', (("a", "é\U0001f600\t"),)),
    ],
    ids=["dollar-brace", "percent-brace", "lone-sigils", "unicode-escapes"],
)
def test_parse_module_path_decodes_hcl_escapes(text, expected):
    assert parse_module_path(text) == expected


@pytest.mark.parametrize(
    "text",
    ["module.a[true]", "module.a[-1]", 'module.a["\\q"]', 'module.a["\\u12"]'],
)
def test_parse_module_path_rejects_non_hcl_keys(text):
    with pytest.raises(ValueError):
        parse_module_path(text)


# --- actions: forget, import, deposed, other, errored ----------------------


@pytest.mark.parametrize("tool", TOOLS)
def test_forget_and_import_are_detected(tool):
    changes = by_address(built("forget_import", tool))

    forgotten = changes["terraform_data.forgotten"]
    assert forgotten.action == Action.FORGET
    assert not forgotten.importing

    imported = changes["random_id.imported"]
    assert imported.action == Action.IMPORT
    assert imported.importing
    assert imported.changed == ()

    replaced = changes["random_id.imported_replaced"]
    assert replaced.action == Action.REPLACE
    assert replaced.importing
    assert "keepers" in replaced.changed


def test_an_import_that_updates_keeps_update_and_the_flag():
    data = _synthetic({"x": "v"}, {}, actions=["update"])
    change = data["resource_changes"][0]["change"]
    change.update(before={"x": "u"}, importing={"id": "i"})

    modelled = _change(data)

    assert modelled.action == Action.UPDATE
    assert modelled.importing
    assert modelled.changed == ("x",)


@pytest.mark.parametrize(
    ("actions", "create_first"),
    [(["forget", "create"], False), (["create", "forget"], True)],
)
def test_a_replace_that_forgets_is_a_replace_with_the_flag(actions, create_first):
    change = _change(_synthetic({"x": "v"}, {}, actions=actions))

    assert change.action == Action.REPLACE
    assert change.forget
    assert change.create_before_destroy is create_first
    assert change.actions == tuple(actions)


def test_an_undocumented_action_list_is_shown_as_other():
    change = _change(_synthetic({"x": "v"}, {}, actions=["open"]))

    assert change.action == Action.OTHER
    assert change.actions == ("open",)


def test_an_undocumented_output_action_is_shown_as_other():
    data = _synthetic({}, {})
    data["output_changes"] = {
        "o": {"actions": ["delete", "create"], "after": "v"},
        "p": {"actions": ["renew"], "after": "w"},
    }

    outputs = {o.name: o for o in build_config(Plan("x", data)).outputs}

    assert outputs["o"].action == Action.REPLACE
    assert outputs["p"].action == Action.OTHER
    assert outputs["p"].actions == ("renew",)


@pytest.mark.parametrize("tool", TOOLS)
def test_a_deposed_object_is_modelled(tool):
    # No credential-free config makes a deposed object, so this is the
    # generated every_action plan with one entry turned into one: a delete
    # of a deposed object of a create_before_destroy replace.
    data = raw("every_action", tool)
    entry = next(
        e
        for e in data["resource_changes"]
        if e["address"] == "terraform_data.replaced_cbd"
    )
    deposed = copy.deepcopy(entry)
    deposed["deposed"] = "0a1b2c3d"
    deposed["change"]["actions"] = ["delete"]
    deposed["change"]["after"] = None
    deposed["change"]["after_unknown"] = {}
    deposed["action_reason"] = "delete_because_no_resource_config"
    data["resource_changes"].append(deposed)

    changes = [
        c
        for c in built("every_action", tool, data).changes
        if c.address.full == "terraform_data.replaced_cbd"
    ]

    assert [(c.action, c.deposed) for c in changes] == [
        (Action.REPLACE, None),
        (Action.DELETE, "0a1b2c3d"),
    ]


@pytest.mark.parametrize("tool", TOOLS)
def test_an_errored_plan_is_failed_not_clean(tool):
    data = raw("every_action", tool)
    data["errored"] = True

    config = built("every_action", tool, data)

    assert config.failed
    assert not config.clean
    assert config.changes == ()


# --- the public models -----------------------------------------------------


def test_models_are_frozen_and_forbid_extra_fields():
    config = built("every_action")
    change = config.changes[0]

    with pytest.raises(model.ValidationError):
        change.action = Action.DELETE

    with pytest.raises(model.ValidationError, match="extra"):
        ConfigPlan.model_validate({"name": "x", "failed": False, "bogus": 1})


def test_our_models_hide_input_in_errors():
    with pytest.raises(model.ValidationError) as info:
        ConfigPlan.model_validate({"name": "x", "failed": f"{CANARY}-X"})

    assert CANARY not in str(info.value)


def test_a_dumped_model_validates_back_to_itself():
    config = built("sensitive")

    assert ConfigPlan.model_validate_json(config.model_dump_json()) == config


# --- the Masked marker -----------------------------------------------------


def _masked_and_plain(value):
    """Every string leaf and map key equal to a mask's text, with its type."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key.startswith(MASK):
                yield key

            yield from _masked_and_plain(item)

    elif isinstance(value, list):
        for item in value:
            yield from _masked_and_plain(item)

    elif isinstance(value, str) and value == MASK:
        yield value


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("case", CASES)
def test_every_masked_value_carries_the_marker(case, tool):
    config = built(case, tool)
    found = [
        leaf
        for item in (*config.changes, *config.outputs)
        for leaf in _masked_and_plain(item.after)
    ]

    # No fixture holds the text "<masked>" itself, so every hit is a mask.
    assert all(isinstance(leaf, Masked) for leaf in found)

    if case == "sensitive":
        assert found


def test_by_value_and_key_masks_carry_the_marker():
    after = _after(
        _synthetic(
            {
                "pw": "hunter22",
                "copy": "hunter22",
                "tags": {"hunter22": "v"},
                "real": "<masked>",
            },
            {"pw": True},
        )
    )

    assert isinstance(after["pw"], Masked)
    assert isinstance(after["copy"], Masked)
    assert all(isinstance(key, Masked) for key in after["tags"])
    assert after["real"] == MASK
    assert not isinstance(after["real"], Masked)


def test_the_marker_survives_a_dump_as_plain_text():
    config = built("sensitive")
    dumped = json.loads(config.model_dump_json())

    assert MASK in json.dumps(dumped)
    assert config == built("sensitive")


# --- identifiers and keys (#29) --------------------------------------------

# Every ordinary value the `ordinary` case holds under a mark, each equal to
# or inside an identifier or key elsewhere in its plan.
ORDINARY = {"terraform_data", "data", "modules", "hosts", "input", "example"}


@pytest.mark.parametrize("tool", TOOLS)
def test_ordinary_values_under_a_mark_mask_no_identifier_or_key(tool):
    data = raw("ordinary", tool)
    config = built("ordinary", tool, data)

    # Positive control: the plan marks the object that holds them, and the
    # old 6-character substring rule would have matched "example".
    marked = [e["change"]["after_sensitive"]["input"] for e in data["resource_changes"]]
    assert {"settings": True} in marked
    assert set(data["variables"]["settings"]["value"].values()) >= ORDINARY

    for change in config.changes:
        assert change.address.type == "terraform_data"
        assert change.address.name in ("copy", "data")
        assert change.address.full in {e["address"] for e in data["resource_changes"]}
        assert "input" in change.after

        for name, key in change.address.module:
            assert name == "modules"
            assert key in ("a.example", "b.example")
            assert not isinstance(key, Masked)

    assert {o.name for o in config.outputs} == {"hosts", "modules"}
    assert config.outputs[0].after == {
        "a.example": "a.example",
        "b.example": "b.example",
    }

    copy_ = by_address(config)["terraform_data.copy"]
    assert copy_.after["input"]["plain"] == "terraform_data-modules-example"

    # The canary is still masked: by mark, and by substring in the unmarked
    # copy inside a longer string.
    assert CANARY in json.dumps(data)
    assert CANARY not in serialised(config)
    assert isinstance(copy_.after["input"]["url"], Masked)

    rules = {(note.item, note.rule) for note in config.masking}
    assert ("terraform_data.copy", model.Rule.SUBSTRING) in rules


def _entry(address, module_address=None, index=None, actions=("create",), **extra):
    rest = address[len(module_address) + 1 :] if module_address else address
    type_, name = rest.split("[")[0].split(".")[-2:]
    change = {
        "actions": list(actions),
        "before": None,
        "after": {"v": "plain"},
        "before_sensitive": False,
        "after_sensitive": {},
        "after_unknown": {},
    }

    return {
        "address": address,
        "module_address": module_address,
        "mode": "managed",
        "type": type_,
        "name": name,
        "index": index,
        "change": change,
        **extra,
    }


def _with_entries(secret_values, *entries) -> dict:
    """A plan whose first entry marks ``secret_values``, then ``entries``."""
    data = _synthetic(secret_values, dict.fromkeys(secret_values, True))
    data["resource_changes"] += list(entries)

    return data


def test_identifiers_are_never_masked_by_value():
    data = _with_entries(
        {
            "t": "linode_instance",
            "n": "this",
            "m": "servers",
            "o": "hosts",
            "a": "input",
            "act": "update",
            "long": "linode_instance_config_interface",
            # Secret-shaped and inside a name below: the substring rule
            # would take it, and must not.
            "inside": "erver01a",
        },
        _entry(
            'module.servers["h"].linode_instance.server01a',
            module_address='module.servers["h"]',
            actions=("update",),
        ),
    )
    entry = data["resource_changes"][1]["change"]
    entry["before"], entry["after"] = {"input": "old"}, {"input": "new"}
    data["output_changes"] = {
        "hosts": {"actions": ["create"], "after": "x", "after_unknown": False}
    }

    config = build_config(Plan("x", data))
    change = by_address(config)['module.servers["h"].linode_instance.server01a']

    assert change.address.type == "linode_instance"
    assert change.address.name == "server01a"
    assert change.address.module == (("servers", "h"),)
    assert change.actions == ("update",)
    assert change.changed == ("input",)
    assert list(change.after) == ["input"]
    assert [o.name for o in config.outputs] == ["hosts"]


def test_an_instance_key_is_masked_by_the_value_rule():
    data = _with_entries(
        {
            "label": "a.example",
            "part": "example",
            "token": "TOKEN-0123456789ab",
            "n": 100,
        },
        _entry(
            'module.m["a.example"].x_thing.b',
            module_address='module.m["a.example"]',
        ),
        _entry(
            'module.m["b.example"].x_thing.c', module_address='module.m["b.example"]'
        ),
        _entry("x_thing.d[100]", index=100),
        _entry('x_thing.e["a.example"]', index="a.example"),
        _entry('x_thing.f["k-TOKEN-0123456789ab"]', index="k-TOKEN-0123456789ab"),
    )

    changes = build_config(Plan("x", data)).changes
    addresses = [change.address for change in changes[1:]]

    # Numbered by first appearance, not by sorting the originals: sorted,
    # 100 would be #1.
    assert addresses[0].module == (("m", f"{MASK}#1"),)
    assert addresses[0].full == f"module.m[{MASK}#1].x_thing.b"
    assert addresses[2].index == f"{MASK}#2"
    assert addresses[3].index == f"{MASK}#1"

    # "example" is a plain name under 16 characters: equal keys only.
    assert addresses[1].module == (("m", "b.example"),)
    assert addresses[1].full == 'module.m["b.example"].x_thing.c'

    # A key embedding a secret-shaped value is masked by substring.
    assert addresses[4].index == f"{MASK}#3"
    assert addresses[4].full == f"x_thing.f[{MASK}#3]"
    assert all(
        isinstance(key, Masked)
        for key in (addresses[0].module[0][1], addresses[2].index)
    )


def _moved(previous: str) -> dict:
    return _entry(
        'x_thing.new["k"]', index="k", actions=("no-op",), previous_address=previous
    )


@pytest.mark.parametrize(
    ("previous", "shown"),
    [
        ('x_thing.old["a.example"]', f"x_thing.old[{MASK}#1]"),
        (
            'module.m["a.example"].data.x_thing.old',
            f"module.m[{MASK}#1].data.x_thing.old",
        ),
        ('x_thing.old["k-TOKEN-0123456789ab"]', f"x_thing.old[{MASK}#1]"),
        (
            'module.m["8080"].x_thing.old[8080]',
            f"module.m[{MASK}#1].x_thing.old[{MASK}#2]",
        ),
        ('x_thing.old["b.example"]', 'x_thing.old["b.example"]'),
        ("x_thing.old", "x_thing.old"),
    ],
)
def test_a_previous_address_masks_its_keys_as_an_address_does(previous, shown):
    secrets = {"label": "a.example", "token": "TOKEN-0123456789ab", "port": 8080}
    config = build_config(Plan("x", _with_entries(secrets, _moved(previous))))

    [move] = [c for c in config.changes if c.action == Action.MOVE]

    assert move.previous_address == shown

    parts = [n.part for n in config.masking if n.item == move.address.full]
    assert parts == ["previous address"] * shown.count(MASK)


def test_a_previous_address_never_shows_a_key_the_current_one_masks():
    move = _entry(
        'x_thing.new["a.example"]',
        index="a.example",
        actions=("no-op",),
        previous_address='x_thing.old["a.example"]',
    )
    [_, change] = build_config(
        Plan("x", _with_entries({"label": "a.example"}, move))
    ).changes

    assert change.address.index == f"{MASK}#1"
    assert change.previous_address == f"x_thing.old[{MASK}#1]"


def test_a_previous_address_that_does_not_parse_is_masked_whole():
    config = build_config(Plan("x", _with_entries({}, _moved("not an address"))))
    [move] = [c for c in config.changes if c.action == Action.MOVE]

    assert move.previous_address == MASK
    assert isinstance(move.previous_address, Masked)
    assert [n.rule for n in config.masking] == [model.Rule.UNPARSED]


@pytest.mark.parametrize(
    ("text", "shaped"),
    [
        ("SENSITIVE-CANARY-1", True),
        ("Pa55w0rd!xyz", True),
        ("hunter22", True),
        ("linode/grub2", True),
        ("ghp_0123456789abcdefABCD", True),
        ("QWxhZGRpbjpvcGVuU2VzYW1l", True),
        ("correct horse battery", True),
        ("1234567890", True),
        ("linode", False),
        ("harleydev.com", False),
        ("correcthorsebatterystaple", False),
        ("us-central.linodeobjects.com", False),
        ("/etc/ssl/certs/ca-certificates.crt", False),
        ("LINODE_INSTANCE_CONFIG", False),
        ("Linode.Instance-Config", False),
        ("----------------", False),
    ],
)
def test_secret_shaped(text, shaped):
    assert model.secret_shaped(text) is shaped


@pytest.mark.parametrize(
    ("text", "eligible"),
    [
        ("hunter", False),
        ("hunt3r", True),
        ("hunt3", False),
        ("Pa55w0rd!xyz", True),
        ("linode", False),
        ("harleydev.com", False),
        ("abcdefghijklmno", False),
        ("abcdefghijklmnop", True),
        ("correcthorsebatterystaple", True),
    ],
)
def test_substring_eligible(text, eligible):
    assert model.substring_eligible(text) is eligible


@pytest.mark.parametrize(
    "key",
    ["a.example", 'q"uote', "back\\slash", "new\nline", "${tmpl}", "%{dir}", "é‮"],
)
def test_hcl_quote_is_the_inverse_of_the_address_parser(key):
    quoted = model._hcl_quote(key)

    assert model._hcl_string(quoted, 0) == (key, len(quoted))


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("case", CASES)
def test_a_rebuilt_address_reads_as_the_tool_printed_it(case, tool):
    for entry in raw(case, tool)["resource_changes"]:
        path = parse_module_path(entry.get("module_address"))
        text = model._format_address(
            path, entry["mode"], entry["type"], entry["name"], entry.get("index")
        )

        assert text == entry["address"]


# --- masking notes (#29) ---------------------------------------------------


def test_every_mask_is_noted_with_its_rule_and_never_its_value():
    secret = "hunter22-hunter22"
    data = _synthetic(
        {
            "pw": secret,
            "copy": secret,
            "url": f"https://{secret}@h/",
            "tags": {secret: "v"},
            "pin": "4821",
        },
        {"pw": True, "pin": True},
    )

    notes = build_config(Plan("x", data)).masking
    found = {(n.part, n.path, n.rule) for n in notes}

    assert found == {
        ("value", ("pw",), model.Rule.MARK),
        ("value", ("pin",), model.Rule.MARK),
        ("value", ("copy",), model.Rule.EXACT),
        ("value", ("url",), model.Rule.SUBSTRING),
        ("key", ("tags", f"{MASK}#1"), model.Rule.EXACT),
    }

    by_value = [n for n in notes if n.rule != model.Rule.MARK]
    assert all(
        n.source == model.Origin(item="x_thing.a", side="after", path=("pw",))
        for n in by_value
    )
    assert secret not in json.dumps([n.model_dump() for n in notes])


def test_a_note_source_masks_a_secret_key_on_its_path():
    secret = "hunter22-hunter22"
    data = _synthetic(
        {"pw": secret, "m": {secret: "also-secret-value"}, "copy": "also-secret-value"},
        {"pw": True, "m": {secret: True}},
    )

    notes = build_config(Plan("x", data)).masking
    [copy_note] = [n for n in notes if n.path == ("copy",)]
    assert copy_note.source is not None

    assert copy_note.source.path == ("m", MASK)
    assert isinstance(copy_note.source.path[1], Masked)
    assert secret not in json.dumps([n.model_dump() for n in notes])


def test_a_note_counts_the_other_places_its_secret_was_collected():
    data = _synthetic(
        {"a": "shared-secret", "b": "shared-secret", "c": "shared-secret"},
        {"a": True, "b": True},
    )
    data["variables"] = {"v": {"value": "shared-secret"}}
    data["configuration"]["root_module"]["variables"] = {"v": {"sensitive": True}}

    [note] = [n for n in build_config(Plan("x", data)).masking if n.path == ("c",)]
    assert note.source is not None

    assert note.source.path == ("a",)
    assert note.more == 2


def test_a_note_counts_places_not_sides():
    data = _synthetic({"a": "shared-secret", "c": "shared-secret"}, {"a": True})
    change = data["resource_changes"][0]["change"]
    change["before"], change["before_sensitive"] = {"a": "shared-secret"}, {"a": True}
    change["actions"] = ["update"]

    [note] = [n for n in build_config(Plan("x", data)).masking if n.path == ("c",)]

    # Before and after at one path are one place.
    assert note.more == 0


def test_a_dropped_entry_with_a_masked_key_is_noted():
    dropped = _entry(
        'x_thing.quiet["a.example"]', index="a.example", actions=("no-op",)
    )
    config = build_config(Plan("x", _with_entries({"label": "a.example"}, dropped)))

    assert [c.address.full for c in config.changes] == ["x_thing.a"]
    assert [(n.item, n.part) for n in config.masking if n.rule != model.Rule.MARK] == [
        (f"x_thing.quiet[{MASK}#1]", "instance key")
    ]


def test_an_address_our_model_refuses_is_an_input_error(monkeypatch):
    monkeypatch.setattr(model, "_shown_key", lambda key, keys: object())

    with pytest.raises(InputError, match=r"^x: resource_changes\[0\]: cannot be"):
        build_config(Plan("x", _synthetic({"a": "b"}, {})))


def test_parse_address_splits_module_resource_and_key():
    assert model.parse_address('module.a["k"].module.b[0].data.x_thing.c["i"]') == (
        (("a", "k"), ("b", 0)),
        "data.x_thing.c",
        "i",
    )

    for bad in ("module.a", "x_thing", 'x_thing.c["i"', "x_thing.c.d"):
        with pytest.raises(ValueError):
            model.parse_address(bad)


# --- whole-marked outputs (#31) -------------------------------------------


@pytest.mark.parametrize("tool", TOOLS)
def test_a_whole_marked_output_masks_but_collects_nothing(tool):
    data = raw("whole_marks", tool)
    config = built("whole_marks", tool, data)
    changes = by_address(config)

    # Positive control: the output holds the keys, users and sizes under a
    # mark of true on the whole map.
    change = data["output_changes"]["server_configs"]
    assert change["after_sensitive"] is True
    assert set(change["after"]) == {"a.example", "b.example"}

    [output] = config.outputs
    assert output.after == MASK

    # Its leaves were not collected, so the same names elsewhere show.
    for key in ("a.example", "b.example"):
        address = changes[f'module.hosts["{key}"].terraform_data.this'].address
        assert address.module == (("hosts", key),)
        assert not isinstance(address.module[0][1], Masked)

    host = changes['module.hosts["a.example"].terraform_data.this']
    assert host.after["input"]["user"] == "admin"
    assert host.after["input"]["label"] == "a.example"

    accounts = changes["terraform_data.accounts"].after["input"]
    assert accounts["authorized_users"] == ["admin", "deploy"]
    assert accounts["sizes"] == ["g6-standard-2", "g6-nanode-1"]

    # The scalar secret is collected: marked, and in its unmarked copy.
    assert host.after["input"]["password"] == MASK
    assert isinstance(accounts["login"], Masked)
    assert CANARY in json.dumps(data)
    assert CANARY not in serialised(config)

    assert [n.rule for n in config.masking if n.rule != model.Rule.MARK] == [
        model.Rule.SUBSTRING
    ]


def _with_output(data: dict, after, after_sensitive) -> dict:
    data["output_changes"] = {
        "configs": {
            "actions": ["create"],
            "after": after,
            "after_sensitive": after_sensitive,
            "after_unknown": False,
        }
    }
    return data


@pytest.mark.parametrize(
    ("value", "marks"),
    [
        ({"a.example": {"user": "admin"}}, True),
        ({"a.example": {"user": "admin"}}, [True]),
        ([{"user": "admin"}], {"a.example": True}),
        ([{"user": "admin"}, {"user": "admin"}], [True]),
    ],
    ids=["whole", "list-marks-on-map", "map-marks-on-list", "short-marks"],
)
def test_an_output_masked_whole_collects_no_container(value, marks):
    # A mark of true, and marks whose shape disagrees with the value, both
    # mask the container whole; neither collects it.
    data = _with_output(
        _synthetic({"user": "admin", "host": "a.example"}, {}), value, marks
    )
    config = build_config(Plan("x", data))

    assert config.outputs[0].after == MASK
    assert config.changes[0].after == {"user": "admin", "host": "a.example"}


def test_a_scalar_output_marked_whole_is_still_collected():
    data = _with_output(
        _synthetic({"copy": "hunter22", "url": "https://u:hunter22@h/"}, {}),
        "hunter22",
        True,
    )

    assert _after(data) == {"copy": MASK, "url": MASK}


@pytest.mark.parametrize(
    "marks",
    [{"m": True}, {"m": {"pw": True}}, {"l": True}, {"o": {"deeper": True}}],
)
def test_a_resource_collects_every_container_it_marks(marks):
    after = {
        "m": {"pw": "hunter22"},
        "l": ["hunter22"],
        "o": {"deeper": {"pw": "hunter22"}},
        "copy": "hunter22",
    }

    assert _after(_synthetic(after, marks))["copy"] == MASK


def test_a_set_marked_whole_collects_its_tokens():
    # cty cannot mark one element of a set, so a provider marks it whole;
    # the computed copy of one element is unmarked.
    token = "tok3n-0123456789"
    after = _after(
        _synthetic({"x": ["plain", token], "computed": f"Bearer {token}"}, {"x": True})
    )

    assert after == {"x": MASK, "computed": MASK}


def test_an_object_variables_secret_is_masked_wherever_it_appears():
    data = _synthetic(
        {
            "a": "object-secret-1",
            "url": "https://u:object-secret-1@db/app",
            "k": {"object-secret-1": "v"},
        },
        {},
    )
    data["variables"] = {"o": {"value": {"pw": "object-secret-1"}}}
    data["configuration"]["root_module"]["variables"] = {"o": {"sensitive": True}}

    assert _after(data) == {"a": MASK, "url": MASK, "k": {f"{MASK}#1": "v"}}


def test_a_container_default_of_a_sensitive_variable_is_collected():
    data = _synthetic({"a": "default-secret-9"}, {})
    data["configuration"]["root_module"]["variables"] = {
        "o": {"sensitive": True, "default": ["default-secret-9"]}
    }

    assert _after(data) == {"a": MASK}
