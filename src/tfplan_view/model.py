"""Build the change model every renderer shares, masking secrets as it goes.

This is the only module that reads a raw plan, and nothing raw escapes it.
The plan side is validated into private ``_Raw*`` models; the public models
are built only from values that have already been masked, so a renderer, a
``model_dump()`` or a ``model_dump_json()`` cannot reach a sensitive value.

Masking runs two rules, and each one alone leaks on real plans:

* **By mark.** A path ``before_sensitive`` / ``after_sensitive`` marks true,
  at any depth, is replaced by :data:`MASK`. So is every value of an output
  whose change or declaration is sensitive.
* **By value.** Every value found at a marked path, and every value and
  default of a variable declared sensitive, is collected. Any leaf, map key
  or kept string that equals a collected value, or contains a collected
  string of at least :data:`MIN_SUBSTRING` characters, is masked too. Plans
  copy sensitive values into attributes nothing marks (a provider's computed
  ``output`` derived from a sensitive ``input`` is the common case), and only
  this rule catches those copies.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from enum import StrEnum
from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    JsonValue,
    ValidationError,
    field_validator,
    model_validator,
)

from tfplan_view.sources import InputError, Plan, Source, load_plan

MASK = "(sensitive)"

# A collected string shorter than this masks only a leaf it equals whole, not
# every string containing it. Six is the smallest length that keeps "true",
# "false", "none", "null" and four- or five-digit ports from blanking every
# string they occur in; anything that long or longer masks by substring.
MIN_SUBSTRING = 6

SUPPORTED_FORMAT_MAJOR = 1


class Action(StrEnum):
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    REPLACE = "replace"
    MOVE = "move"
    FORGET = "forget"
    IMPORT = "import"


# Module path step: (module call name, its for_each/count key or None).
ModuleStep = tuple[str, str | int | None]


# --- the plan side: validated, never exported ------------------------------


class _PlanSide(BaseModel):
    # Both tools add fields between versions, so unknown ones are ignored.
    # Strict, so a mistyped flag such as "sensitive": "false" is refused
    # rather than coerced.
    model_config = ConfigDict(
        extra="ignore", frozen=True, strict=True, hide_input_in_errors=True
    )


class _RawChange(_PlanSide):
    actions: list[str]
    before: JsonValue = None
    after: JsonValue = None
    before_sensitive: JsonValue = None
    after_sensitive: JsonValue = None
    after_unknown: JsonValue = None
    importing: dict[str, JsonValue] | None = None


class _RawResourceChange(_PlanSide):
    address: str
    module_address: str | None = None
    mode: str
    type: str
    name: str
    index: str | int | None = None
    previous_address: str | None = None
    change: _RawChange


class _RawOutputChange(_PlanSide):
    actions: list[str]
    before: JsonValue = None
    after: JsonValue = None
    before_sensitive: JsonValue = None
    after_sensitive: JsonValue = None
    after_unknown: JsonValue = None


class _RawVariableDecl(_PlanSide):
    sensitive: bool = False
    default: JsonValue = None


class _RawOutputDecl(_PlanSide):
    sensitive: bool = False


class _RawModuleCall(_PlanSide):
    module: _RawModule | None = None


class _RawModule(_PlanSide):
    variables: dict[str, _RawVariableDecl] = {}
    outputs: dict[str, _RawOutputDecl] = {}
    module_calls: dict[str, _RawModuleCall] = {}


class _RawConfiguration(_PlanSide):
    root_module: _RawModule | None = None


class _RawVariableValue(_PlanSide):
    value: JsonValue = None


class _RawPlan(_PlanSide):
    format_version: str
    errored: bool = False
    resource_changes: list[_RawResourceChange] | None = None
    output_changes: dict[str, _RawOutputChange] | None = None
    configuration: _RawConfiguration | None = None
    variables: dict[str, _RawVariableValue] | None = None

    @model_validator(mode="before")
    @classmethod
    def _is_a_plan(cls, data: Any) -> Any:
        # State JSON carries format_version too; only a plan has these.
        if isinstance(data, dict) and not (
            "resource_changes" in data or "planned_values" in data
        ):
            raise ValueError("not a plan (no resource_changes or planned_values)")

        return data

    @field_validator("format_version")
    @classmethod
    def _major_is_supported(cls, value: str) -> str:
        if value.split(".", 1)[0] != str(SUPPORTED_FORMAT_MAJOR):
            raise ValueError(
                f"unsupported plan format_version (need {SUPPORTED_FORMAT_MAJOR}.x)"
            )

        return value


_RawModuleCall.model_rebuild()

# Only these may appear in an error's location; any other string there is a
# key from the plan itself (a variable or output name, say) and is elided.
_FIELD_NAMES = frozenset(
    name
    for model in (
        _RawPlan,
        _RawResourceChange,
        _RawChange,
        _RawOutputChange,
        _RawConfiguration,
        _RawModule,
        _RawModuleCall,
        _RawVariableDecl,
        _RawOutputDecl,
        _RawVariableValue,
    )
    for name in model.model_fields
)


def _describe(error: ValidationError) -> str:
    """One line for a validation error, naming no value from the plan."""
    # Without the input, url and context, an entry holds only its location,
    # error type and the message, which Pydantic writes without the input.
    errors = error.errors(include_input=False, include_url=False, include_context=False)
    first = errors[0]

    loc = ".".join(
        str(part) if isinstance(part, int) or part in _FIELD_NAMES else "…"
        for part in first["loc"]
    )
    where = f" at {loc}" if loc else ""
    more = f" (and {len(errors) - 1} more)" if len(errors) > 1 else ""

    message = first["msg"].removeprefix("Value error, ")

    return f"invalid plan JSON{where}: {message}{more}"


# --- the public model ------------------------------------------------------


class _Ours(BaseModel):
    # Built only by this module, so an unknown field is a bug, not drift.
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Address(_Ours):
    """A resource address, split into its parts; ``full`` is the string."""

    module: tuple[ModuleStep, ...]
    mode: str
    type: str
    name: str
    index: str | int | None
    full: str


class Change(_Ours):
    """One resource change in one config, with every secret already masked.

    ``changed`` names the top-level attributes that differ, for update and
    replace only. ``after_unknown`` mirrors ``after``'s shape with ``True``
    wherever the value is not known until apply (absent from ``after``).
    ``create_before_destroy`` is set for a replace planned ``+/-``.
    ``importing`` is set for an import, whether alone (action ``import``) or
    combined with an update or replace. ``previous_address`` is set when a
    ``moved`` block renamed it.
    """

    config: str
    action: Action
    address: Address
    changed: tuple[str, ...]
    before: JsonValue
    after: JsonValue
    after_unknown: JsonValue
    create_before_destroy: bool = False
    importing: bool = False
    previous_address: str | None = None

    @property
    def resource_type(self) -> str:
        return self.address.type


class OutputChange(_Ours):
    """One root output change, its values masked like a resource's."""

    config: str
    name: str
    action: Action
    before: JsonValue
    after: JsonValue
    after_unknown: JsonValue
    sensitive: bool


class ConfigPlan(_Ours):
    """One config's changes.

    ``failed`` means it did not plan: no plan was given, or the plan says it
    errored. A failed config carries no changes, since an errored plan's are
    incomplete.
    """

    name: str
    failed: bool
    changes: tuple[Change, ...] = ()
    outputs: tuple[OutputChange, ...] = ()

    @property
    def clean(self) -> bool:
        """True only for a config that planned and has nothing to change."""
        return not self.failed and not self.changes and not self.outputs


def load_config(source: Source) -> ConfigPlan:
    """Read one source and build its model. Raises InputError."""
    return build_config(load_plan(source))


def build_config(plan: Plan) -> ConfigPlan:
    """Build one config's model from a loaded plan. Raises InputError.

    Error messages name the config and what is wrong, never a value from the
    plan: the file holds secrets.
    """
    if plan.data is None:
        return ConfigPlan(name=plan.name, failed=True)

    try:
        raw = _RawPlan.model_validate(plan.data)
    except ValidationError as exc:
        raise InputError(f"{plan.name}: {_describe(exc)}") from None

    if raw.errored:
        return ConfigPlan(name=plan.name, failed=True)

    return _build(plan.name, raw)


def _build(name: str, raw: _RawPlan) -> ConfigPlan:
    resource_changes = raw.resource_changes or []
    output_changes = raw.output_changes or {}
    root = (raw.configuration and raw.configuration.root_module) or _RawModule()

    secrets = _Secrets()

    # Every entry contributes, no-op and read included: a secret held by a
    # resource that is not changing can still be copied into one that is.
    for entry in resource_changes:
        change = entry.change
        secrets.add_marked(change.before, change.before_sensitive)
        secrets.add_marked(change.after, change.after_sensitive)

    sensitive_outputs = {key for key, decl in root.outputs.items() if decl.sensitive}

    for key, change in output_changes.items():
        before_marks, after_marks = _output_marks(key, change, sensitive_outputs)
        secrets.add_marked(change.before, before_marks)
        secrets.add_marked(change.after, after_marks)

    _add_sensitive_variables(secrets, root, raw.variables or {})

    changes = tuple(
        change
        for index, entry in enumerate(resource_changes)
        if (change := _resource_change(name, index, entry, secrets)) is not None
    )

    outputs = tuple(
        output
        for key, change in sorted(output_changes.items())
        if (output := _output_change(name, key, change, sensitive_outputs, secrets))
        is not None
    )

    return ConfigPlan(name=name, failed=False, changes=changes, outputs=outputs)


# --- actions ---------------------------------------------------------------

_RESOURCE_ACTIONS: dict[tuple[str, ...], tuple[Action | None, bool]] = {
    ("create",): (Action.CREATE, False),
    ("update",): (Action.UPDATE, False),
    ("delete",): (Action.DELETE, False),
    ("delete", "create"): (Action.REPLACE, False),
    ("create", "delete"): (Action.REPLACE, True),
    ("forget",): (Action.FORGET, False),
    ("no-op",): (None, False),
    ("read",): (None, False),
}


def _resource_change(
    config: str, index: int, entry: _RawResourceChange, secrets: _Secrets
) -> Change | None:
    change = entry.change
    actions = tuple(change.actions)

    if actions not in _RESOURCE_ACTIONS:
        raise InputError(f"{config}: resource_changes[{index}]: unsupported actions")

    action, create_first = _RESOURCE_ACTIONS[actions]
    previous = entry.previous_address
    importing = change.importing is not None

    # A no-op is shown only when it does something else: an import, or a
    # rename by a moved block. An import that also moves is shown as import.
    if action is None:
        if actions != ("no-op",):
            return None

        if importing:
            action = Action.IMPORT

        elif previous:
            action = Action.MOVE

        else:
            return None

    changed: tuple[str, ...] = ()

    if action in (Action.UPDATE, Action.REPLACE):
        changed = tuple(
            secrets.scrub_text(key)
            for key in _changed_keys(change.before, change.after, change.after_unknown)
        )

    return Change(
        config=config,
        action=action,
        address=_address(entry, secrets),
        changed=changed,
        before=secrets.mask(change.before, change.before_sensitive),
        after=secrets.mask(change.after, change.after_sensitive),
        after_unknown=secrets.scrub_keys(change.after_unknown),
        create_before_destroy=create_first,
        importing=importing,
        previous_address=secrets.scrub_text(previous) if previous else None,
    )


def _changed_keys(before: Any, after: Any, unknown: Any) -> list[str]:
    before = before if isinstance(before, dict) else {}
    after = after if isinstance(after, dict) else {}
    unknown = unknown if isinstance(unknown, dict) else {}

    return sorted(
        key
        for key in before.keys() | after.keys() | unknown.keys()
        if before.get(key) != after.get(key) or _any_true(unknown.get(key))
    )


_OUTPUT_ACTIONS = {
    ("create",): Action.CREATE,
    ("update",): Action.UPDATE,
    ("delete",): Action.DELETE,
    ("no-op",): None,
}


def _output_marks(
    key: str, change: _RawOutputChange, sensitive_outputs: set[str]
) -> tuple[Any, Any]:
    # A declared-sensitive output is masked whole, whatever the change marks.
    if key in sensitive_outputs:
        return True, True

    return change.before_sensitive, change.after_sensitive


def _output_change(
    config: str,
    key: str,
    change: _RawOutputChange,
    sensitive_outputs: set[str],
    secrets: _Secrets,
) -> OutputChange | None:
    actions = tuple(change.actions)

    if actions not in _OUTPUT_ACTIONS:
        raise InputError(f"{config}: output_changes: unsupported actions")

    action = _OUTPUT_ACTIONS[actions]

    if action is None:
        return None

    before_marks, after_marks = _output_marks(key, change, sensitive_outputs)

    return OutputChange(
        config=config,
        name=secrets.scrub_text(key),
        action=action,
        before=secrets.mask(change.before, before_marks),
        after=secrets.mask(change.after, after_marks),
        after_unknown=secrets.scrub_keys(change.after_unknown),
        sensitive=_any_true(before_marks) or _any_true(after_marks),
    )


# --- addresses -------------------------------------------------------------

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
_DECODER = json.JSONDecoder()


def parse_module_path(text: str | None) -> tuple[ModuleStep, ...]:
    """Split ``module.a["k"].module.b[0]`` into ``(("a", "k"), ("b", 0))``.

    Keys are JSON literals in the address, so they are decoded as JSON and a
    key holding ``"]`` or ``.`` parses correctly. Raises ValueError.
    """
    if not text:
        return ()

    steps: list[ModuleStep] = []
    pos = 0

    while True:
        if not text.startswith("module.", pos):
            raise ValueError("module address step does not start with module.")

        match = _IDENT.match(text, pos + len("module."))

        if match is None:
            raise ValueError("module address step has no name")

        pos = match.end()
        key: str | int | None = None

        if text.startswith("[", pos):
            key, pos = _DECODER.raw_decode(text, pos + 1)

            if not isinstance(key, str | int) or not text.startswith("]", pos):
                raise ValueError("module address key is malformed")

            pos += 1

        steps.append((match.group(), key))

        if pos == len(text):
            return tuple(steps)

        if not text.startswith(".", pos):
            raise ValueError("module address has trailing text")

        pos += 1


def _address(entry: _RawResourceChange, secrets: _Secrets) -> Address:
    try:
        path = parse_module_path(entry.module_address)
    except ValueError as exc:
        raise InputError("malformed module_address") from exc

    module = tuple(
        (secrets.scrub_text(name), _scrub_key(key, secrets)) for name, key in path
    )

    return Address(
        module=module,
        mode=entry.mode,
        type=secrets.scrub_text(entry.type),
        name=secrets.scrub_text(entry.name),
        index=_scrub_key(entry.index, secrets),
        full=secrets.scrub_text(entry.address),
    )


def _scrub_key(key: str | int | None, secrets: _Secrets) -> str | int | None:
    if key is None:
        return None

    return secrets.scrub_leaf(key)


# --- masking ---------------------------------------------------------------


def _leaves(value: Any) -> Iterator[Any]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _leaves(item)

    elif isinstance(value, list):
        for item in value:
            yield from _leaves(item)

    else:
        yield value


def _any_true(marks: Any) -> bool:
    if marks is True:
        return True

    if isinstance(marks, dict):
        return any(_any_true(item) for item in marks.values())

    if isinstance(marks, list):
        return any(_any_true(item) for item in marks)

    return False


def _text(leaf: Any) -> str | None:
    """A leaf as Terraform would print it, for comparison; None for null."""
    if leaf is None:
        return None

    if isinstance(leaf, bool):
        return "true" if leaf else "false"

    if isinstance(leaf, float) and leaf.is_integer():
        return str(int(leaf))

    return str(leaf)


def _marked_leaves(value: Any, marks: Any) -> Iterator[Any]:
    """Every leaf of ``value`` that sits at or under a true mark."""
    if marks is True:
        yield from _leaves(value)

    elif isinstance(marks, dict) and isinstance(value, dict):
        for key, sub in marks.items():
            if key in value:
                yield from _marked_leaves(value[key], sub)

    elif isinstance(marks, list) and isinstance(value, list):
        for item, sub in zip(value, marks, strict=False):
            yield from _marked_leaves(item, sub)

    # Marks and value disagree in shape: take everything under a mark that
    # holds any true, rather than guess which part it meant.
    elif _any_true(marks):
        yield from _leaves(value)


def _mask_marked(value: Any, marks: Any) -> Any:
    """A copy of ``value`` with every path ``marks`` marks true replaced."""
    if marks is True:
        return MASK

    if isinstance(marks, dict) and isinstance(value, dict):
        return {key: _mask_marked(item, marks.get(key)) for key, item in value.items()}

    if isinstance(marks, list) and isinstance(value, list):
        return [
            _mask_marked(item, marks[i] if i < len(marks) else None)
            for i, item in enumerate(value)
        ]

    if _any_true(marks):
        return MASK

    return _copy(value)


def _copy(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _copy(item) for key, item in value.items()}

    if isinstance(value, list):
        return [_copy(item) for item in value]

    return value


def _add_sensitive_variables(
    secrets: _Secrets, root: _RawModule, values: dict[str, _RawVariableValue]
) -> None:
    """Collect root variables' values and every declared default, if sensitive.

    Both tools put ``sensitive`` on the declaration under ``configuration``;
    the values given for a run are in the plan's top-level ``variables``.
    Module variables' values are not in the plan, so only their defaults are.
    """
    for key, decl in root.variables.items():
        if decl.sensitive and key in values:
            secrets.add_marked(values[key].value, True)

    stack = [root]

    while stack:
        module = stack.pop()

        for decl in module.variables.values():
            if decl.sensitive and "default" in decl.model_fields_set:
                secrets.add_marked(decl.default, True)

        stack.extend(
            call.module for call in module.module_calls.values() if call.module
        )


class _Secrets:
    """The values collected for the by-value rule, and the rule itself."""

    def __init__(self) -> None:
        self._exact: set[str] = set()
        self._substrings: set[str] = set()

    def add_marked(self, value: Any, marks: Any) -> None:
        for leaf in _marked_leaves(value, marks):
            text = _text(leaf)

            # Null and the empty string disclose nothing, and masking every
            # one of them would blank most of a plan.
            if not text:
                continue

            self._exact.add(text)

            if len(text) >= MIN_SUBSTRING:
                self._substrings.add(text)

    def matches(self, leaf: Any) -> bool:
        text = _text(leaf)

        if text is None:
            return False

        if text in self._exact:
            return True

        return any(secret in text for secret in self._substrings)

    def scrub_leaf(self, leaf: Any) -> Any:
        return MASK if self.matches(leaf) else leaf

    def scrub_text(self, text: str) -> str:
        return MASK if self.matches(text) else text

    def scrub_value(self, value: Any) -> Any:
        if isinstance(value, dict):
            return {
                self.scrub_text(key): self.scrub_value(item)
                for key, item in value.items()
            }

        if isinstance(value, list):
            return [self.scrub_value(item) for item in value]

        return self.scrub_leaf(value)

    def scrub_keys(self, marks: Any) -> Any:
        """Mask map keys in an ``after_unknown`` tree; its leaves are bools."""
        if isinstance(marks, dict):
            return {
                self.scrub_text(key): self.scrub_keys(item)
                for key, item in marks.items()
            }

        if isinstance(marks, list):
            return [self.scrub_keys(item) for item in marks]

        return marks

    def mask(self, value: Any, marks: Any) -> Any:
        """Both rules: by mark first, then by value over what is left."""
        return self.scrub_value(_mask_marked(value, marks))
