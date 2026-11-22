import copy
import json
from pathlib import Path

import pytest

from tfplan_view import model
from tfplan_view.model import (
    MASK,
    Action,
    ConfigPlan,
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
        change = changes.get(entry["address"])

        if change is None:
            continue

        for side in ("before", "after"):
            marked = list(
                _marked_values(
                    getattr(change, side), entry["change"][f"{side}_sensitive"]
                )
            )
            seen += len(marked)
            assert marked == [MASK] * len(marked), (entry["address"], side)

    # One marked resource path per canary, 1 to 8: a walk that read nothing
    # would pass the loop above.
    assert seen == 8

    [output] = config.outputs
    assert output.sensitive
    assert output.before == output.after == MASK


@pytest.mark.parametrize("tool", TOOLS)
def test_by_value_masks_unmarked_copies(tool, monkeypatch):
    # The by-mark rule off; values are still collected from marked paths.
    monkeypatch.setattr(model, "_mask_marked", lambda value, marks: model._copy(value))

    config = built("sensitive", tool)

    assert CANARY not in serialised(config)

    # The unmarked copies themselves, which only this rule reaches.
    changes = by_address(config)
    assert changes["terraform_data.top"].before["output"] == MASK
    assert changes["terraform_data.destroyed"].before["output"] == MASK
    assert changes["terraform_data.in_map"].before["output"]["secret"] == MASK
    assert changes["terraform_data.in_list"].before["output"][0]["token"] == MASK
    assert changes["terraform_data.in_map"].before["output"]["plain"] == (
        "visible-map-value"
    )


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
    text = serialised(built("sensitive", tool, _strip_marks(raw("sensitive", tool))))

    for n in (4, 5, 6, 8):
        assert f"{CANARY}-{n}" not in text

    # Positive control: canary 1 exists only at marked paths, so it shows.
    assert f"{CANARY}-1" in text


@pytest.mark.parametrize("tool", TOOLS)
def test_declared_sensitive_output_is_masked_without_change_marks(tool):
    data = raw("sensitive", tool)

    for change in data["output_changes"].values():
        change["before_sensitive"] = change["after_sensitive"] = False

    [output] = built("sensitive", tool, data).outputs

    assert output.sensitive
    assert output.before == output.after == MASK


def _synthetic(after: dict, after_sensitive: dict, variables=None) -> dict:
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
                    "actions": ["create"],
                    "before": None,
                    "after": after,
                    "before_sensitive": False,
                    "after_sensitive": after_sensitive,
                    "after_unknown": {},
                },
            }
        ],
    }


def _after(data: dict):
    [change] = build_config(Plan("x", data)).changes
    return change.after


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


def test_by_value_matches_across_types():
    after = _after(
        _synthetic({"n": 123456, "s": "123456", "t": "id-123456"}, {"n": True})
    )

    assert after == {"n": MASK, "s": MASK, "t": MASK}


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

    assert after == {"pw": MASK, "tags": {MASK: "v", "k": "v"}}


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
        ({"format_version": "1.2", "resource_changes": {}}, "invalid plan JSON"),
        (
            {"format_version": "1.2", "resource_changes": [{"x": "SECRET-X"}]},
            "invalid plan JSON at resource_changes.0",
        ),
    ],
    ids=["major-2", "not-a-string", "state", "not-a-list", "entry-missing-change"],
)
def test_invalid_plans_are_input_errors(data, message):
    with pytest.raises(InputError, match=message) as info:
        build_config(Plan("servers", data))

    assert str(info.value).startswith("servers:")
    assert "SECRET-X" not in str(info.value)


def test_an_unsupported_action_is_an_input_error_naming_no_content():
    data = _synthetic({}, {})
    data["resource_changes"][0]["change"]["actions"] = ["SECRET-X"]

    with pytest.raises(InputError, match="unsupported actions") as info:
        build_config(Plan("servers", data))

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

    bad_version = copy.deepcopy(good)
    bad_version["format_version"] = f"{CANARY}-X"

    return {
        "wrong-type": wrong_type,
        "actions-not-a-list": bad_actions,
        "sensitive-not-a-bool": bad_flag,
        "variable-not-an-object": bad_variable,
        "format-version": bad_version,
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


def test_a_mistyped_sensitive_flag_is_refused_not_coerced():
    data = _synthetic({"x": "v"}, {})
    data["configuration"]["root_module"]["variables"] = {"v": {"sensitive": "false"}}

    with pytest.raises(InputError, match="sensitive"):
        build_config(Plan("servers", data))


# --- forget, import, errored -----------------------------------------------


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
    data = _synthetic({"x": "v"}, {})
    change = data["resource_changes"][0]["change"]
    change.update(actions=["update"], before={"x": "u"}, importing={"id": "i"})

    [modelled] = build_config(Plan("x", data)).changes

    assert modelled.action == Action.UPDATE
    assert modelled.importing
    assert modelled.changed == ("x",)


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


def test_a_dumped_model_validates_back_to_itself():
    config = built("sensitive")

    assert ConfigPlan.model_validate_json(config.model_dump_json()) == config
