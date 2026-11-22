"""Build the change model every renderer shares, masking secrets as it goes.

This is the only module that reads a raw plan, and nothing raw escapes it.
The plan side is validated into private ``_Raw*`` models; the public models
are built only from values that have already been masked, so a renderer, a
``model_dump()`` or a ``model_dump_json()`` cannot reach a sensitive value.

The model keeps no ``before`` value at all: only the names of the attributes
that change, and the masked ``after``. A secret that exists only in the
prior state (a deleted resource, a rotated value, an attribute whose mark
the prior state lost) therefore has nowhere to appear.

Masking ``after`` runs two rules, and each one alone leaks on real plans:

* **By mark.** A path ``after_sensitive`` marks true, at any depth, is
  replaced by :data:`MASK`, and so is a list whose marks are a different
  length, or a value whose marks have a different shape and mark anything.
  So is every value of an output whose change or declaration is sensitive.
* **By value.** Values found under a mark (``before_sensitive`` included),
  and the values and defaults of variables declared sensitive, are
  collected. Any string leaf, map key or kept name equal to a collected
  string, or containing one of at least :data:`MIN_SUBSTRING` characters,
  is masked; any number equal in value to a collected number is masked,
  whether it is written as a number or a string. Booleans and numbers of
  fewer than :data:`MIN_NUMBER_DIGITS` digits are never collected: the
  first rule still masks them where they are marked. Plans copy sensitive
  values into attributes nothing marks (a provider's computed ``output``
  derived from a sensitive ``input`` is the common case), and only this
  rule catches those copies.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, JsonValue, PlainValidator, ValidationError

from tfplan_view.sources import InputError, Plan, Source, load_plan

MASK = "(sensitive)"


class Masked(str):
    """A value or map key the model masked, as opposed to one the plan holds.

    It equals and serialises as its text (:data:`MASK`, or ``(sensitive)#n``
    for a key), so masking reads the same everywhere; only ``isinstance``
    tells it from a plan string that happens to spell the same thing, which
    is how a renderer shows the two differently.
    """

    __slots__ = ()


MASKED = Masked(MASK)


def _check_json(value: Any) -> Any:
    """Accept a JSON value as it is, Masked strings included.

    JsonValue's own validation rebuilds every str as a plain str, which
    would erase the Masked type, so this checks the shape and returns the
    object unchanged.
    """
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("map key is not a string")

            _check_json(item)

    elif isinstance(value, list):
        for item in value:
            _check_json(item)

    elif value is not None and not isinstance(value, str | int | float):
        raise ValueError("not a JSON value")

    return value


# The masked view of a planned value: JSON, with Masked where it was masked.
MaskedJson = Annotated[Any, PlainValidator(_check_json)]

# A collected string shorter than this masks only a leaf it equals whole, not
# every string containing it. Six is the smallest length that keeps "true",
# "false", "none", "null" and four- or five-digit ports from blanking every
# string they occur in; anything that long or longer masks by substring.
MIN_SUBSTRING = 6

# A sensitive number with fewer digits than this is not collected: 0, 1, 2
# and small counts are in every plan, and masking each copy would blank it.
MIN_NUMBER_DIGITS = 3

SUPPORTED_FORMAT_MAJOR = 1

_NUMBER_TEXT = re.compile(r"-?\d+(\.\d+)?([eE][-+]?\d+)?")


class Action(StrEnum):
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    REPLACE = "replace"
    MOVE = "move"
    FORGET = "forget"
    IMPORT = "import"
    OTHER = "other"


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
    deposed: str | None = None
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


_RawModuleCall.model_rebuild()


def _describe(error: ValidationError) -> str:
    """Name a validation error by its type and top-level section only.

    Pydantic's ``msg`` interpolates the input for several error types, and
    a location below the section can hold a key from the plan (a variable
    or output name), so neither is printed.
    """
    errors = error.errors(include_input=False, include_url=False, include_context=False)
    first = errors[0]
    loc = first["loc"]

    where = ""

    if loc and isinstance(loc[0], str) and loc[0] in _RawPlan.model_fields:
        where = loc[0]

        if where == "resource_changes" and len(loc) > 1 and isinstance(loc[1], int):
            where += f"[{loc[1]}]"

        where = f" in {where}"

    more = f" (and {len(errors) - 1} more)" if len(errors) > 1 else ""

    return f"invalid plan JSON{where}: {first['type']}{more}"


def _model_error(error: ValidationError) -> str:
    types = sorted({e["type"] for e in error.errors(include_input=False)})
    return f"cannot be modelled ({', '.join(types)})"


# --- the public model ------------------------------------------------------


class _Ours(BaseModel):
    # Built only by this module, so an unknown field is a bug, not drift.
    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, hide_input_in_errors=True
    )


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

    There is no ``before``: ``changed`` names the top-level attributes that
    differ (update and replace only), and ``after`` is the masked planned
    value. ``after_unknown`` mirrors ``after``'s shape with ``True`` wherever
    the value is not known until apply (absent from ``after``); under a mask
    it is a single bool. A masked map key is ``(sensitive)#n`` in both,
    numbered in the sorted order of the original keys.

    ``create_before_destroy`` is set for a replace planned ``+/-``;
    ``forget`` for a replace that forgets the old object instead of
    destroying it; ``importing`` for an import, alone (action ``import``)
    or with an update or replace. ``deposed`` names the deposed object a
    change applies to. ``actions`` is the plan's own action list, which is
    all an ``other`` action carries.
    """

    config: str
    action: Action
    actions: tuple[str, ...]
    address: Address
    changed: tuple[str, ...]
    after: MaskedJson
    after_unknown: MaskedJson
    create_before_destroy: bool = False
    forget: bool = False
    importing: bool = False
    deposed: str | None = None
    previous_address: str | None = None

    @property
    def resource_type(self) -> str:
        return self.address.type


class OutputChange(_Ours):
    """One root output change. Only the masked ``after`` value is kept."""

    config: str
    name: str
    action: Action
    actions: tuple[str, ...]
    after: MaskedJson
    after_unknown: MaskedJson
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

    _check_is_plan(plan.name, plan.data)

    try:
        raw = _RawPlan.model_validate(plan.data)
    except ValidationError as exc:
        raise InputError(f"{plan.name}: {_describe(exc)}") from None

    if raw.errored:
        return ConfigPlan(name=plan.name, failed=True)

    return _build(plan.name, raw)


def _check_is_plan(name: str, data: dict[str, Any]) -> None:
    version = data.get("format_version")
    major = version.split(".", 1)[0] if isinstance(version, str) else None

    if major != str(SUPPORTED_FORMAT_MAJOR):
        raise InputError(
            f"{name}: unsupported plan format_version (need {SUPPORTED_FORMAT_MAJOR}.x)"
        )

    # State JSON carries format_version too; only a plan has these.
    if "resource_changes" not in data and "planned_values" not in data:
        raise InputError(f"{name}: not a plan (no resource_changes or planned_values)")


def _build(name: str, raw: _RawPlan) -> ConfigPlan:
    resource_changes = raw.resource_changes or []
    output_changes = sorted((raw.output_changes or {}).items())
    root = (raw.configuration and raw.configuration.root_module) or _RawModule()

    secrets = _Secrets()

    # Every entry contributes, no-op and read included: a secret held by a
    # resource that is not changing can still be copied into one that is.
    for entry in resource_changes:
        change = entry.change
        secrets.add_marked(change.before, change.before_sensitive)
        secrets.add_marked(change.after, change.after_sensitive)

    sensitive_outputs = {key for key, decl in root.outputs.items() if decl.sensitive}

    for key, change in output_changes:
        before_marks, after_marks = _output_marks(key, change, sensitive_outputs)
        secrets.add_marked(change.before, before_marks)
        secrets.add_marked(change.after, after_marks)

    _add_sensitive_variables(secrets, root, raw.variables or {})

    changes: list[Change] = []

    for index, entry in enumerate(resource_changes):
        where = f"{name}: resource_changes[{index}]"

        try:
            change = _resource_change(name, where, entry, secrets)
        except ValidationError as exc:
            raise InputError(f"{where}: {_model_error(exc)}") from None

        if change is not None:
            changes.append(change)

    outputs: list[OutputChange] = []

    for index, (key, change) in enumerate(output_changes):
        try:
            output = _output_change(name, key, change, sensitive_outputs, secrets)
        except ValidationError as exc:
            where = f"{name}: output_changes[{index}]"
            raise InputError(f"{where}: {_model_error(exc)}") from None

        if output is not None:
            outputs.append(output)

    return ConfigPlan(
        name=name, failed=False, changes=tuple(changes), outputs=tuple(outputs)
    )


# --- actions ---------------------------------------------------------------

# (action, create_before_destroy, forget) for every list either tool emits,
# from both tools' `internal/command/jsonplan` actionString.
_ACTIONS: dict[tuple[str, ...], tuple[Action | None, bool, bool]] = {
    ("create",): (Action.CREATE, False, False),
    ("update",): (Action.UPDATE, False, False),
    ("delete",): (Action.DELETE, False, False),
    ("delete", "create"): (Action.REPLACE, False, False),
    ("create", "delete"): (Action.REPLACE, True, False),
    ("forget", "create"): (Action.REPLACE, False, True),
    ("create", "forget"): (Action.REPLACE, True, True),
    ("forget",): (Action.FORGET, False, False),
    ("no-op",): (None, False, False),
    ("read",): (None, False, False),
}


def _action(actions: tuple[str, ...]) -> tuple[Action | None, bool, bool]:
    # A list neither tool documents is still shown, never refused.
    return _ACTIONS.get(actions, (Action.OTHER, False, False))


def _resource_change(
    config: str, where: str, entry: _RawResourceChange, secrets: _Secrets
) -> Change | None:
    change = entry.change
    actions = tuple(change.actions)
    action, create_first, forget = _action(actions)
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

    after, after_unknown = secrets.view(
        change.after, change.after_sensitive, change.after_unknown
    )

    return Change(
        config=config,
        action=action,
        actions=tuple(secrets.scrub_text(a) for a in actions),
        address=_address(where, entry, secrets),
        changed=changed,
        after=after,
        after_unknown=after_unknown,
        create_before_destroy=create_first,
        forget=forget,
        importing=importing,
        deposed=secrets.scrub_text(entry.deposed) if entry.deposed else None,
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
    action, _, _ = _action(actions)

    if action is None:
        return None

    before_marks, after_marks = _output_marks(key, change, sensitive_outputs)
    after, after_unknown = secrets.view(change.after, after_marks, change.after_unknown)

    return OutputChange(
        config=config,
        name=secrets.scrub_text(key),
        action=action,
        actions=tuple(secrets.scrub_text(a) for a in actions),
        after=after,
        after_unknown=after_unknown,
        sensitive=_any_true(before_marks) or _any_true(after_marks),
    )


# --- addresses -------------------------------------------------------------

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
_INT_KEY = re.compile(r"\d+")
_HEX = re.compile(r"[0-9A-Fa-f]+")
_SIMPLE_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}
_UNICODE_WIDTH = {"u": 4, "U": 8}


def _hcl_string(text: str, pos: int) -> tuple[str, int]:
    """Decode the HCL quoted string whose opening quote is ``text[pos]``.

    Both tools quote an instance key with HCL's rules (``toHCLQuotedString``
    in their ``internal/addrs``): ``\\n \\r \\t \\" \\\\``, ``\\uNNNN`` and
    ``\\UNNNNNNNN``, and a doubled ``$${`` / ``%%{`` for a literal template
    introducer. Returns the string and the position after its closing
    quote. Raises ValueError.
    """
    out: list[str] = []
    pos += 1

    while pos < len(text):
        char = text[pos]

        if char == '"':
            return "".join(out), pos + 1

        if char == "\\":
            code = text[pos + 1 : pos + 2]

            if code in _SIMPLE_ESCAPES:
                out.append(_SIMPLE_ESCAPES[code])
                pos += 2
                continue

            width = _UNICODE_WIDTH.get(code, 0)
            digits = text[pos + 2 : pos + 2 + width]

            if not width or len(digits) != width or not _HEX.fullmatch(digits):
                raise ValueError("bad escape in module address key")

            out.append(chr(int(digits, 16)))
            pos += 2 + width
            continue

        if char in "$%" and text.startswith(char + "{", pos + 1):
            out.append(char + "{")
            pos += 3
            continue

        out.append(char)
        pos += 1

    raise ValueError("unterminated module address key")


def parse_module_path(text: str | None) -> tuple[ModuleStep, ...]:
    """Split ``module.a["k"].module.b[0]`` into ``(("a", "k"), ("b", 0))``.

    A string key is decoded with HCL's quoting rules, so a key holding
    ``"]``, ``.`` or ``${`` parses correctly; a numeric key is digits only.
    Raises ValueError.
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

        if text.startswith('["', pos):
            key, pos = _hcl_string(text, pos + 1)

        elif text.startswith("[", pos):
            number = _INT_KEY.match(text, pos + 1)

            if number is None:
                raise ValueError("module address key is malformed")

            key, pos = int(number.group()), number.end()

        if key is not None:
            if not text.startswith("]", pos):
                raise ValueError("module address key is malformed")

            pos += 1

        steps.append((match.group(), key))

        if pos == len(text):
            return tuple(steps)

        if not text.startswith(".", pos):
            raise ValueError("module address has trailing text")

        pos += 1


def _address(where: str, entry: _RawResourceChange, secrets: _Secrets) -> Address:
    try:
        path = parse_module_path(entry.module_address)
    except ValueError:
        raise InputError(f"{where}: malformed module_address") from None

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

    return MASK if secrets.matches(key) else key


# --- masking ---------------------------------------------------------------

# A key absent from a map or list: distinct from a present null.
_MISSING: Any = object()


def _leaves(value: Any) -> Iterator[Any]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _leaves(item)

    elif isinstance(value, list):
        for item in value:
            yield from _leaves(item)

    elif value is not _MISSING:
        yield value


def _any_true(marks: Any) -> bool:
    if marks is True:
        return True

    if isinstance(marks, dict):
        return any(_any_true(item) for item in marks.values())

    if isinstance(marks, list):
        return any(_any_true(item) for item in marks)

    return False


def _masks_whole(value: Any, marks: Any) -> bool:
    """Whether the by-mark rule masks ``value`` entirely at this level."""
    if marks is True:
        return True

    if isinstance(marks, list) and isinstance(value, list):
        # Elements past the marks would otherwise be neither collected nor
        # masked, so a length mismatch masks the list.
        return len(marks) != len(value)

    if isinstance(marks, dict) and isinstance(value, dict):
        return False

    # Marks and value disagree in shape: mask everything under a mark that
    # holds any true, rather than guess which part it meant.
    return value is not _MISSING and _any_true(marks)


def _marked_leaves(value: Any, marks: Any) -> Iterator[Any]:
    """Every leaf of ``value`` the by-mark rule masks."""
    if _masks_whole(value, marks):
        yield from _leaves(value)

    elif isinstance(marks, dict) and isinstance(value, dict):
        for key, sub in marks.items():
            if key in value:
                yield from _marked_leaves(value[key], sub)

    elif isinstance(marks, list) and isinstance(value, list):
        for item, sub in zip(value, marks, strict=True):
            yield from _marked_leaves(item, sub)


def _number(leaf: Any) -> Decimal | None:
    """A number leaf, or a string spelling one, as a Decimal; else None."""
    if isinstance(leaf, bool):
        return None

    if isinstance(leaf, int | float):
        text = repr(leaf)

    elif isinstance(leaf, str) and _NUMBER_TEXT.fullmatch(leaf):
        text = leaf

    else:
        return None

    try:
        number = Decimal(text)
    except InvalidOperation:
        return None

    return number if number.is_finite() else None


def _plain(number: Decimal) -> str:
    """A number as plain digits: ``1.0`` and ``1`` both read ``1``."""
    return format(number.normalize(), "f")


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
    """The values collected for the by-value rule, and both rules applied."""

    def __init__(self) -> None:
        self._strings: set[str] = set()
        self._substrings: set[str] = set()
        self._numbers: set[Decimal] = set()

    def add_marked(self, value: Any, marks: Any) -> None:
        for leaf in _marked_leaves(value, marks):
            self._add(leaf)

    def _add(self, leaf: Any) -> None:
        # Only numbers and strings are kept, so a boolean (one bit, and every
        # plan is full of them) or a null is never collected; the mark still
        # masks it where it is marked.
        number = _number(leaf)

        if number is not None:
            text = _plain(number)

            if sum(char.isdigit() for char in text) >= MIN_NUMBER_DIGITS:
                self._numbers.add(number)

                if len(text) >= MIN_SUBSTRING:
                    self._substrings.add(text)

        # The empty string discloses nothing either.
        if isinstance(leaf, str) and leaf:
            self._strings.add(leaf)

            if len(leaf) >= MIN_SUBSTRING:
                self._substrings.add(leaf)

    def matches(self, leaf: Any) -> bool:
        # A boolean leaf is never masked by value, even by a secret string
        # that spells one.
        if leaf is None or isinstance(leaf, bool):
            return False

        number = _number(leaf)

        if number is not None and number in self._numbers:
            return True

        text = leaf if isinstance(leaf, str) else repr(leaf)

        if text in self._strings:
            return True

        return any(secret in text for secret in self._substrings)

    def scrub_text(self, text: str) -> str:
        return MASK if self.matches(text) else text

    def _key_names(self, keys: Iterable[str]) -> dict[str, str]:
        """Each key's shown name: itself, or ``(sensitive)#n`` if it matches.

        Masked keys are numbered in the sorted order of the originals, so
        ``after`` and ``after_unknown`` name the same key the same way, and
        two masked keys in one map stay two entries.
        """
        names = {}
        count = 0

        for key in sorted(keys):
            if self.matches(key):
                count += 1
                names[key] = Masked(f"{MASK}#{count}")

            else:
                names[key] = key

        return names

    def view(self, value: Any, marks: Any, unknown: Any) -> tuple[Any, Any]:
        """The masked value and its ``after_unknown``, built in one walk.

        Every ``after_unknown`` leaf becomes a bool, and a subtree under a
        mask is a single bool, so keys of a sensitive map that is still
        unknown never show.
        """
        masked, unknown_view = self._view(value, marks, unknown)

        return (None if masked is _MISSING else masked), unknown_view

    def _view(self, value: Any, marks: Any, unknown: Any) -> tuple[Any, Any]:
        if _masks_whole(value, marks):
            return (_MISSING if value is _MISSING else MASKED), _any_true(unknown)

        if isinstance(value, dict) or (value is _MISSING and isinstance(unknown, dict)):
            return self._view_map(value, marks, unknown)

        if isinstance(value, list) or (value is _MISSING and isinstance(unknown, list)):
            return self._view_list(value, marks, unknown)

        if value is not _MISSING and self.matches(value):
            value = MASKED

        return value, _any_true(unknown)

    def _view_map(self, value: Any, marks: Any, unknown: Any) -> tuple[Any, Any]:
        values = value if isinstance(value, dict) else {}
        unknowns = unknown if isinstance(unknown, dict) else {}
        sub_marks = marks if isinstance(marks, dict) else {}

        out_value: dict[str, Any] = {}
        out_unknown: dict[str, Any] = {}

        for key, name in self._key_names(values.keys() | unknowns.keys()).items():
            sub_value, sub_unknown = self._view(
                values.get(key, _MISSING), sub_marks.get(key), unknowns.get(key)
            )

            if sub_value is not _MISSING:
                out_value[name] = sub_value

            if key in unknowns:
                out_unknown[name] = sub_unknown

        if value is _MISSING:
            return _MISSING, out_unknown

        return out_value, (
            out_unknown if isinstance(unknown, dict) else unknown is True
        )

    def _view_list(self, value: Any, marks: Any, unknown: Any) -> tuple[Any, Any]:
        values = value if isinstance(value, list) else []
        unknowns = unknown if isinstance(unknown, list) else []
        sub_marks = marks if isinstance(marks, list) else []

        out_value: list[Any] = []
        out_unknown: list[Any] = []

        for i in range(max(len(values), len(unknowns))):
            sub_value, sub_unknown = self._view(
                values[i] if i < len(values) else _MISSING,
                sub_marks[i] if i < len(sub_marks) else None,
                unknowns[i] if i < len(unknowns) else None,
            )

            if sub_value is not _MISSING:
                out_value.append(sub_value)

            if i < len(unknowns):
                out_unknown.append(sub_unknown)

        if value is _MISSING:
            return _MISSING, out_unknown

        return out_value, (
            out_unknown if isinstance(unknown, list) else unknown is True
        )
