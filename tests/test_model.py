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


# --- no before values ------------------------------------------------------


def test_the_model_holds_no_before_value():
    assert "before" not in model.Change.model_fields
    assert "before" not in model.OutputChange.model_fields


@pytest.mark.parametrize("tool", TOOLS)
def test_a_secret_only_in_before_has_nowhere_to_appear(tool):
    # Canaries 1, 2, 3 and 7 exist only on the before side: in values whose
    # before marks were lost, and in a deleted resource and output.
    data = _strip_marks(raw("sensitive", tool))
    data["variables"] = {}

    text = serialised(built("sensitive", tool, data))

    # Positive control: the plan still holds them, unmarked.
    for n in (1, 2, 3, 7):
        assert f"{CANARY}-{n}" in json.dumps(data)
        assert f"{CANARY}-{n}" not in text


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
    after = _after(
        _synthetic({"a": "", "b": None, "c": "", "d": None}, {"a": True, "b": True})
    )

    assert after == {"a": MASK, "b": MASK, "c": "", "d": None}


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
                "a": "alpha-secret",
                "b": "bravo-secret",
                "m": {"x-bravo-secret": "known", "x-alpha-secret": "known"},
            },
            {"a": True, "b": True},
            after_unknown={"m": {"x-alpha-secret": False, "x-bravo-secret": True}},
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
    monkeypatch.setattr(model._Secrets, "view", lambda self, *a: (object(), {}))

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

    # No fixture holds the text "(sensitive)" itself, so every hit is a mask.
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
                "real": "(sensitive)",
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
