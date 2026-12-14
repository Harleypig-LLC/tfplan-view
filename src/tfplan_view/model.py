"""Build the change model every renderer shares, masking secrets as it goes.

This is the only module that reads a raw plan, and nothing raw escapes it.
The plan side is validated into private ``_Raw*`` models; the public models
are built only from values that have already been masked, so a renderer, a
``model_dump()`` or a ``model_dump_json()`` cannot reach a sensitive value.

The model keeps a ``before`` value only for an update or a replace, where
the tree shows what changes; every other change keeps none, so a deleted
resource's prior state has nowhere to appear. Each side is masked by its
own marks and nothing else: ``before_sensitive`` says what to mask in
``before``, ``after_sensitive`` what to mask in ``after``, and nothing
reconciles the two. A value masked in ``before`` is :data:`MASK_OLD`, one
masked in ``after`` :data:`MASK_NEW`; nothing records whether the two hid
the same thing.

Masking runs two rules, and each one alone leaks on real plans:

* **By mark.** A path a side's marks (``before_sensitive`` or
  ``after_sensitive``) mark true, at any depth, is
  replaced by the side's marker, and so is a list whose marks are a different
  length or a value whose marks have a different shape, where the marks
  mark anything.
  So is every value of an output whose change or declaration is sensitive.
  A value the rule would mask that is empty (``null``, ``""``, ``[]``,
  ``{}``, or a container of nothing else) is kept empty instead, with no
  note: it holds nothing to hide, and every view leaves an empty value
  out.
* **By value.** Values found under a mark, on either side under that
  side's own marks, and the values and defaults of variables declared sensitive, are
  collected, except that an output masked whole collects only scalars: a
  container it masks whole is masked but not collected. Any string leaf,
  map key or instance key equal to a collected string is masked, and so
  is one containing a collected string that :func:`substring_eligible`
  accepts; any number equal in value to a collected number is masked,
  whether it is written as a number or a string.
  Booleans and numbers of fewer than :data:`MIN_NUMBER_DIGITS` digits are
  never collected: the first rule still masks them where they are marked.
  Plans copy sensitive values into attributes nothing marks (a provider's
  computed ``output`` derived from a sensitive ``input`` is the common
  case), and only this rule catches those copies.

Identifiers come from configuration, not from data, so the by-value rule
never touches a resource type or name, a module or output name, an action
or a resource's top-level attribute names; Terraform marks none of them
either. Deeper keys cannot be told from map keys without the schema, so
they take the rule. An instance key (``for_each`` or ``count``) is data
and takes it too, in the current address and in a previous one alike.

Every mask is recorded as a :class:`MaskNote`, naming what was masked, by
which rule, and where the matching secret was collected; never the value.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator, Sequence
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, JsonValue, PlainValidator, ValidationError

from tfplan_view.sources import InputError, Plan, Source, load_plan

# The masking markers, the one place each is spelt: a value masked in a
# change's prior value, and one masked in its planned value (or anywhere
# with no prior side: an address, an output's key). Every renderer shows
# them bare, where a plan string is always quoted.
MASK_OLD = "<masked old data>"
MASK_NEW = "<masked new data>"


class Masked(str):
    """A value or map key the model masked, as opposed to one the plan holds.

    It equals and serialises as its text (:data:`MASK_OLD` or
    :data:`MASK_NEW`, with ``#n`` after it for a key), so masking reads the
    same everywhere; only ``isinstance`` tells it from a plan string that
    happens to spell the same thing, which is how a renderer shows the two
    differently.
    """

    __slots__ = ()


MASKED = Masked(MASK_NEW)
MASKED_OLD = Masked(MASK_OLD)

# How a masking note names an output, as the renderers do.
OUTPUT_ITEM = "output."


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


def _check_key(value: Any) -> Any:
    """Accept an instance key, path step or text as it is, Masked included."""
    if value is not None and (
        isinstance(value, bool) or not isinstance(value, str | int)
    ):
        raise ValueError("not a string or an integer")

    return value


def _check_step(value: Any) -> Any:
    if value is None:
        raise ValueError("not a string or an integer")

    return _check_key(value)


# A str, int or None that keeps the Masked type, which pydantic's own str
# validation drops; MaskedStep is the same without None.
MaskedKey = Annotated[str | int | None, PlainValidator(_check_key)]
MaskedStep = Annotated[str | int, PlainValidator(_check_step)]

# A collected string masks the strings containing it from MIN_SUBSTRING
# characters if it is secret-shaped, and from MIN_ANY_SUBSTRING whatever its
# shape (see substring_eligible). A shorter plain name ("linode",
# "harleydev.com") masks only a leaf or key it equals whole, so an ordinary
# value under a mark cannot blank every string it occurs in. Six keeps
# "true", "false", "null" and four- or five-digit ports out; sixteen brings a
# lower-case passphrase of words back in.
MIN_SUBSTRING = 6
MIN_ANY_SUBSTRING = 16

# A sensitive number with fewer digits than this is not collected: 0, 1, 2
# and small counts are in every plan, and masking each copy would blank it.
MIN_NUMBER_DIGITS = 3

SUPPORTED_FORMAT_MAJOR = 1

_NUMBER_TEXT = re.compile(r"-?\d+(\.\d+)?([eE][-+]?\d+)?")

# A plain name: letters and the separators of identifiers, hostnames and
# paths, with each run of letters in one case (``linode``, ``LINODE``) or
# capitalised (``Linode``).
_NAME_CHARS = re.compile(r"[A-Za-z._/-]*")
_LETTER_RUN = re.compile(r"[A-Za-z]+")
_ONE_CASE = re.compile(r"[a-z]+|[A-Z]+|[A-Z][a-z]+")


def secret_shaped(text: str) -> bool:
    """Whether ``text`` looks like a token, key or password, not a name.

    A plain name holds only letters and ``. _ / -``, and every run of
    letters in it is all lower case, all upper case or capitalised:
    ``linode``, ``harleydev.com``, ``/etc/ssl/certs``. Anything else is
    secret-shaped: a digit (with or without letters: hex, a UUID, most
    tokens, ``linode/grub2``), any other character (``+ = ~ : @ !``, a
    space), or mixed case inside a run of letters (base64).
    """
    if not _NAME_CHARS.fullmatch(text):
        return True

    return not all(_ONE_CASE.fullmatch(run) for run in _LETTER_RUN.findall(text))


def substring_eligible(text: str) -> bool:
    """Whether ``text``, collected, masks the strings that contain it.

    A secret-shaped value of :data:`MIN_SUBSTRING` characters or more does,
    and so does any value of :data:`MIN_ANY_SUBSTRING` or more, so a
    lower-case passphrase is caught too. A shorter plain name masks only
    what equals it.
    """
    if len(text) >= MIN_ANY_SUBSTRING:
        return True

    return len(text) >= MIN_SUBSTRING and secret_shaped(text)


class Rule(StrEnum):
    """Which rule masked an item."""

    MARK = "mark"
    EXACT = "exact"
    SUBSTRING = "substring"
    # A previous address that does not parse, masked whole.
    UNPARSED = "unparsed"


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
ModuleStep = tuple[str, MaskedKey]

# A step in a path into a value: a map key (Masked where masked) or a list
# index.
PathStep = MaskedStep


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
    replace_paths: list[list[str | int]] | None = None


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


# What each Pydantic error type a plan can raise means, in words. Written
# here rather than taken from Pydantic's ``msg``, which can quote the input.
_ERROR_WORDS = {
    "missing": "a required field is missing",
    "string_type": "expected a string",
    "int_type": "expected an integer",
    "int_from_float": "expected an integer",
    "bool_type": "expected true or false",
    "list_type": "expected a list",
    "dict_type": "expected an object",
    "model_type": "expected an object",
    "model_attributes_type": "expected an object",
    "none_required": "expected null",
    "value_error": "not a valid value",
}


def _error_words(kind: str) -> str:
    """A Pydantic error type in words; an unlisted type is its own name."""
    return _ERROR_WORDS.get(kind, kind)


def _describe(error: ValidationError) -> str:
    """Name a validation error in words and its top-level section only.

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

    return f"invalid plan JSON{where}: {_error_words(first['type'])}{more}"


def _model_error(error: ValidationError) -> str:
    types = sorted({_error_words(e["type"]) for e in error.errors(include_input=False)})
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
    index: MaskedKey
    full: str


class ListPairs(_Ours):
    """The unchanged elements of one list with no pairing key.

    ``path`` is the list's, in the diff's coordinates; each of ``pairs`` is
    a before index and the after index of the element it equals in real
    value, one for one, where nothing in that after element is unknown.
    Only the indexes are kept: the values were compared while both were in
    hand.
    """

    path: tuple[PathStep, ...]
    pairs: tuple[tuple[int, int], ...]


class Change(_Ours):
    """One resource change in one config, with every secret already masked.

    ``changed`` names the top-level attributes that differ, and ``before``
    is the masked prior value; both are set for an update or replace only.
    ``after`` is the masked planned value. ``after_unknown`` mirrors
    ``after``'s shape with ``True`` wherever the value is not known until
    apply (absent from ``after``); under a mask it is a single bool. A
    masked map key is ``<masked>#n``, numbered in the sorted order of that
    value's original keys; a key ``before`` holds and the paired map in
    ``after`` holds too takes ``after``'s name, so the two pair, and only
    the keys ``before`` alone holds are numbered as ``<masked old
    data>#n``. ``replace_paths`` are the attribute paths that force a
    replace; one through a key the by-value rule masks is cut short before
    that key. ``unchanged`` are the paths masked on both sides whose real
    values are equal, in the diff's coordinates (``after``'s index for a
    list element paired by :func:`pair_elements`): the one result of
    comparing them, made while both are in hand, and all that is kept of
    it. ``list_pairs`` holds, for each list with no pairing key, the
    element pairs that are unchanged (:class:`ListPairs`); the diff leaves
    out exactly those. It is None only on a change this module did not
    build, which has no real values to compare.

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
    before: MaskedJson = None
    after: MaskedJson
    after_unknown: MaskedJson
    replace_paths: tuple[tuple[PathStep, ...], ...] = ()
    unchanged: tuple[tuple[PathStep, ...], ...] = ()
    list_pairs: tuple[ListPairs, ...] | None = None
    create_before_destroy: bool = False
    forget: bool = False
    importing: bool = False
    deposed: MaskedKey = None
    previous_address: MaskedKey = None

    @property
    def resource_type(self) -> str:
        return self.address.type


class OutputChange(_Ours):
    """One root output change: the masked ``after``, and ``before`` too for
    an update; ``unchanged`` and ``list_pairs`` as for a :class:`Change`."""

    config: str
    name: str
    action: Action
    actions: tuple[str, ...]
    before: MaskedJson = None
    after: MaskedJson
    after_unknown: MaskedJson
    unchanged: tuple[tuple[PathStep, ...], ...] = ()
    list_pairs: tuple[ListPairs, ...] | None = None
    sensitive: bool


class Origin(_Ours):
    """Where a collected secret was found, never what it is.

    ``item`` is a resource address (masked as the change model masks it),
    ``output.<name>``, ``var.<name>``, or ``module.<call>…var.<name>`` for a
    module variable's default. ``side`` is ``before`` or ``after`` for a
    change, ``value`` or ``default`` for a variable. ``path`` leads to the
    mark, never below it, with every map key the by-value rule would mask
    shown as :data:`MASKED`. ``config`` names the config it was found in
    when that is another config of the run, and is None for its own.
    """

    item: str
    side: str
    path: tuple[PathStep, ...] = ()
    config: str | None = None


MaskPart = Literal["value", "key", "instance key", "previous address", "deposed key"]


class MaskNote(_Ours):
    """One thing the model masked, and why.

    ``item`` is the change's address or ``output.<name>``; ``part`` says
    what in it was masked and ``path`` where, in the same names the model
    shows (a masked key is ``<masked>#n``). ``source`` is where the
    secret that matched was first collected, for the by-value rules, and
    ``more`` how many other places it was collected from too.
    """

    item: str
    part: MaskPart
    path: tuple[PathStep, ...] = ()
    rule: Rule
    source: Origin | None = None
    more: int = 0


class ConfigPlan(_Ours):
    """One config's changes.

    ``failed`` means it did not plan: no plan was given, or the plan says it
    errored. A failed config carries no changes, since an errored plan's are
    incomplete. ``masking`` records every mask applied, in build order.
    """

    name: str
    failed: bool
    changes: tuple[Change, ...] = ()
    outputs: tuple[OutputChange, ...] = ()
    masking: tuple[MaskNote, ...] = ()

    @property
    def clean(self) -> bool:
        """True only for a config that planned and has nothing to change."""
        return not self.failed and not self.changes and not self.outputs


def load_config(source: Source) -> ConfigPlan:
    """Read one source and build its model. Raises InputError."""
    return build_config(load_plan(source))


def load_configs(sources: Iterable[Source]) -> list[ConfigPlan]:
    """Read every source of one run and build their models together, so a
    secret one config holds is masked in all of them. Raises InputError."""
    return build_configs([load_plan(source) for source in sources])


def build_config(plan: Plan) -> ConfigPlan:
    """Build one config's model from a loaded plan. Raises InputError."""
    [config] = build_configs([plan])

    return config


def build_configs(plans: Sequence[Plan]) -> list[ConfigPlan]:
    """Build the models of one run's configs. Raises InputError.

    Secrets are collected from every config before any is masked, an
    errored plan's included, so a secret copied from one config into
    another (by remote state, say) is masked in both. Error messages name
    the config and what is wrong, never a value from the plan: the file
    holds secrets.
    """
    raws: list[_RawPlan | None] = []

    for plan in plans:
        raw = None

        if plan.data is not None:
            _check_is_plan(plan.name, plan.data)

            try:
                raw = _RawPlan.model_validate(plan.data)
            except ValidationError as exc:
                raise InputError(f"{plan.name}: {_describe(exc)}") from None

        raws.append(raw)

    secrets = _Secrets()

    for plan, raw in zip(plans, raws, strict=True):
        if raw is not None:
            _collect(plan.name, raw, secrets)

    # Every config's items are named before any is masked: a mask in one
    # can be explained by a secret found in another.
    prepared = [
        _prepare(plan.name, raw, secrets) if raw is not None else None
        for plan, raw in zip(plans, raws, strict=True)
    ]

    return [
        ConfigPlan(name=plan.name, failed=True)
        if raw is None or raw.errored or ready is None
        else _build(plan.name, raw, ready, secrets)
        for plan, raw, ready in zip(plans, raws, prepared, strict=True)
    ]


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


def _root(raw: _RawPlan) -> _RawModule:
    return (raw.configuration and raw.configuration.root_module) or _RawModule()


def _sensitive_outputs(raw: _RawPlan) -> set[str]:
    return {key for key, decl in _root(raw).outputs.items() if decl.sensitive}


def _collect(name: str, raw: _RawPlan, secrets: _Secrets) -> None:
    """Collect one config's secrets for the by-value rule."""
    sensitive_outputs = _sensitive_outputs(raw)

    # Every entry contributes, no-op and read included: a secret held by a
    # resource that is not changing can still be copied into one that is.
    for index, entry in enumerate(raw.resource_changes or []):
        change = entry.change
        before, after = _Found(name, index, "before"), _Found(name, index, "after")
        secrets.add_marked(change.before, change.before_sensitive, before)
        secrets.add_marked(change.after, change.after_sensitive, after)

    for key, change in sorted((raw.output_changes or {}).items()):
        before_marks, after_marks = _output_marks(key, change, sensitive_outputs)
        item = OUTPUT_ITEM + key
        # An output collects no whole-marked container (_marked_leaves).
        before, after = _Found(name, item, "before"), _Found(name, item, "after")
        secrets.add_marked(change.before, before_marks, before, containers=False)
        secrets.add_marked(change.after, after_marks, after, containers=False)

    _add_sensitive_variables(name, secrets, _root(raw), raw.variables or {})


class _Prepared(NamedTuple):
    keys: dict[_KeyId, tuple[Masked, _Match]]
    addresses: list[Address | None]


def _prepare(name: str, raw: _RawPlan, secrets: _Secrets) -> _Prepared | None:
    """Build one config's addresses and name its items for the notes.

    An errored plan's entries are named by position only: its addresses
    are never built, so a key in one is never shown. Returns None for it.
    """
    resource_changes = raw.resource_changes or []

    if raw.errored:
        secrets.items[name] = [
            f"resource_changes[{index}]" for index in range(len(resource_changes))
        ]
        return None

    # Every instance key is numbered before any address is built, in the
    # order the plan holds them: module keys, the index, then the keys of a
    # previous address, so a moved key reads the same in both.
    paths = [_module_path(entry) for entry in resource_changes]
    keys = _instance_keys(_every_key(resource_changes, paths), secrets)

    # Addresses are built for every entry, shown or not, because a secret
    # collected from a dropped no-op is still reported by where it was.
    addresses: list[Address | None] = []

    for index, (entry, path) in enumerate(zip(resource_changes, paths, strict=True)):
        try:
            addresses.append(_address(entry, path, keys) if path is not None else None)
        except ValidationError as exc:
            where = f"{name}: resource_changes[{index}]"
            raise InputError(f"{where}: {_model_error(exc)}") from None

    secrets.items[name] = [
        address.full if address else f"resource_changes[{index}]"
        for index, address in enumerate(addresses)
    ]

    return _Prepared(keys, addresses)


def _build(
    name: str, raw: _RawPlan, prepared: _Prepared, secrets: _Secrets
) -> ConfigPlan:
    resource_changes = raw.resource_changes or []
    output_changes = sorted((raw.output_changes or {}).items())
    sensitive_outputs = _sensitive_outputs(raw)
    keys, addresses = prepared
    secrets.start(name)

    changes: list[Change] = []

    for index, entry in enumerate(resource_changes):
        where = f"{name}: resource_changes[{index}]"
        address = addresses[index]

        # Noted for dropped entries too: their addresses can be a note's
        # source, and a masked key there is explained like any other.
        if address is not None:
            _note_instance_keys(address, keys, secrets)

        try:
            change = _resource_change(name, where, entry, address, keys, secrets)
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
        name=name,
        failed=False,
        changes=tuple(changes),
        outputs=tuple(outputs),
        masking=tuple(secrets.notes),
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
    config: str,
    where: str,
    entry: _RawResourceChange,
    address: Address | None,
    keys: dict[_KeyId, tuple[Masked, _Match]],
    secrets: _Secrets,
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

    if address is None:
        raise InputError(f"{where}: malformed module_address") from None

    item = address.full

    # Attribute names come from the provider's schema, never from data.
    changed: tuple[str, ...] = ()

    # After first, so a place masked on both sides is noted from after.
    after, after_unknown = secrets.view(
        change.after,
        change.after_sensitive,
        change.after_unknown,
        item,
        attributes=True,
    )

    before: Any = None
    unchanged: tuple[tuple[str | int, ...], ...] = ()
    list_pairs: tuple[ListPairs, ...] = ()
    replace_paths: tuple[tuple[str | int, ...], ...] = ()

    if action in (Action.UPDATE, Action.REPLACE):
        changed = tuple(
            _changed_keys(change.before, change.after, change.after_unknown)
        )
        before, _ = secrets.view(
            change.before,
            change.before_sensitive,
            None,
            item,
            attributes=True,
            side="before",
            other=(change.after, change.after_unknown, after),
        )
        unchanged = tuple(secrets.unchanged)
        list_pairs = tuple(secrets.list_pairs)
        replace_paths = tuple(
            _replace_path(path, secrets) for path in change.replace_paths or ()
        )

    return Change(
        config=config,
        action=action,
        actions=actions,
        address=address,
        changed=changed,
        before=before,
        after=after,
        after_unknown=after_unknown,
        replace_paths=replace_paths,
        unchanged=unchanged,
        list_pairs=list_pairs,
        create_before_destroy=create_first,
        forget=forget,
        importing=importing,
        deposed=(
            secrets.scrub(entry.deposed, item, "deposed key") if entry.deposed else None
        ),
        previous_address=(
            _previous_address(previous, item, keys, secrets) if previous else None
        ),
    )


def _replace_path(
    path: Sequence[str | int], secrets: _Secrets
) -> tuple[str | int, ...]:
    # The first step is an attribute name, from the schema; a deeper key
    # the by-value rule masks ends the path, which then names the nearest
    # container the tree can show without the key.
    out: list[str | int] = []

    for i, step in enumerate(path):
        if i and isinstance(step, str) and secrets.matches(step):
            break

        out.append(step)

    return tuple(out)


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

    # The output's name is configuration; only its value is data.
    after, after_unknown = secrets.view(
        change.after, after_marks, change.after_unknown, OUTPUT_ITEM + key
    )
    before: Any = None
    unchanged: tuple[tuple[str | int, ...], ...] = ()
    list_pairs: tuple[ListPairs, ...] = ()

    if action == Action.UPDATE:
        before, _ = secrets.view(
            change.before,
            before_marks,
            None,
            OUTPUT_ITEM + key,
            side="before",
            other=(change.after, change.after_unknown, after),
        )
        unchanged = tuple(secrets.unchanged)
        list_pairs = tuple(secrets.list_pairs)

    return OutputChange(
        config=config,
        name=key,
        action=action,
        actions=actions,
        before=before,
        after=after,
        after_unknown=after_unknown,
        unchanged=unchanged,
        list_pairs=list_pairs,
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


def _key_at(text: str, pos: int) -> tuple[str | int | None, int]:
    """The instance key at ``text[pos]``, if any, and the position after it."""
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

    return key, pos


def _module_steps(text: str, pos: int) -> tuple[tuple[ModuleStep, ...], int]:
    """The ``module.a["k"].`` steps from ``pos``, and where they end."""
    steps: list[ModuleStep] = []

    while text.startswith("module.", pos):
        match = _IDENT.match(text, pos + len("module."))

        if match is None:
            raise ValueError("module address step has no name")

        key, pos = _key_at(text, match.end())
        steps.append((match.group(), key))

        if pos == len(text):
            break

        if not text.startswith(".", pos):
            raise ValueError("module address has trailing text")

        pos += 1

    return tuple(steps), pos


def parse_module_path(text: str | None) -> tuple[ModuleStep, ...]:
    """Split ``module.a["k"].module.b[0]`` into ``(("a", "k"), ("b", 0))``.

    A string key is decoded with HCL's quoting rules, so a key holding
    ``"]``, ``.`` or ``${`` parses correctly; a numeric key is digits only.
    Raises ValueError.
    """
    if not text:
        return ()

    if not text.startswith("module."):
        raise ValueError("module address step does not start with module.")

    steps, pos = _module_steps(text, 0)

    # A trailing "." is consumed as if a resource followed it.
    if pos != len(text) or text.endswith("."):
        raise ValueError("module address has trailing text")

    return steps


# A resource part of an address: an optional mode, then type and name.
_RESOURCE = re.compile(
    r"(?:(?:data|ephemeral)\.)?[A-Za-z_][A-Za-z0-9_-]*\.[A-Za-z_][A-Za-z0-9_-]*"
)


def parse_address(
    text: str,
) -> tuple[tuple[ModuleStep, ...], str, str | int | None]:
    """Split a resource address into its module steps, resource and key.

    ``module.a["k"].data.x_thing.b[0]`` is ``((("a", "k"),),
    "data.x_thing.b", 0)``. Raises ValueError.
    """
    steps, pos = _module_steps(text, 0)
    match = _RESOURCE.match(text, pos)

    if match is None:
        raise ValueError("address has no resource")

    index, pos = _key_at(text, match.end())

    if pos != len(text):
        raise ValueError("address has trailing text")

    return steps, match.group(), index


def _module_path(entry: _RawResourceChange) -> tuple[ModuleStep, ...] | None:
    """The entry's module path, or None when it does not parse."""
    try:
        return parse_module_path(entry.module_address)
    except ValueError:
        return None


# An instance key with its type, so ``1`` and ``"1"`` stay two keys.
_KeyId = tuple[bool, str | int]


def _key_id(key: str | int) -> _KeyId:
    return (isinstance(key, str), key)


def _every_key(
    entries: list[_RawResourceChange], paths: list[tuple[ModuleStep, ...] | None]
) -> Iterator[str | int | None]:
    for entry, path in zip(entries, paths, strict=True):
        yield from (key for _, key in path or ())
        yield entry.index

        if entry.previous_address:
            try:
                previous, _, index = parse_address(entry.previous_address)
            except ValueError:
                continue

            yield from (key for _, key in previous)
            yield index


def _instance_keys(
    keys: Iterable[str | int | None], secrets: _Secrets
) -> dict[_KeyId, tuple[Masked, _Match]]:
    """Every instance key the by-value rule masks, with its shown name.

    A key is data, so it takes the rule a value does: equal to a collected
    value, or containing one :func:`substring_eligible` accepts. Masked keys
    are ``(sensitive)#n``, numbered by first appearance in the plan (a
    sorted order would tell how the originals compare), so two instances
    stay two and one key reads the same in every address.
    """
    found: dict[_KeyId, _Match] = {}

    for key in keys:
        if key is None or _key_id(key) in found:
            continue

        match = secrets.matches(key)

        if match:
            found[_key_id(key)] = match

    return {
        key: (Masked(f"{MASK_NEW}#{n}"), match)
        for n, (key, match) in enumerate(found.items(), 1)
    }


def _shown_key(
    key: str | int | None, keys: dict[_KeyId, tuple[Masked, _Match]]
) -> str | int | None:
    if key is None or _key_id(key) not in keys:
        return key

    return keys[_key_id(key)][0]


def _previous_address(
    text: str,
    item: str,
    keys: dict[_KeyId, tuple[Masked, _Match]],
    secrets: _Secrets,
) -> str:
    """A moved resource's previous address, its keys masked as the current
    address's are.

    One that does not parse is masked whole, since its keys cannot be found.
    """
    try:
        path, resource, index = parse_address(text)
    except ValueError:
        secrets.note(item, "previous address", (), Rule.UNPARSED)
        return MASKED

    module = tuple((name, _shown_key(key, keys)) for name, key in path)
    shown = _shown_key(index, keys)
    masked = [k for k in [k for _, k in module] + [shown] if isinstance(k, Masked)]

    if not masked:
        return text

    matches = dict(keys.values())

    for key in masked:
        match = matches[key]
        secrets.note(item, "previous address", (key,), match.rule, match)

    steps = [f"module.{call}{_key_text(key)}" for call, key in module]
    steps.append(resource + _key_text(shown))

    return ".".join(steps)


def _address(
    entry: _RawResourceChange,
    path: tuple[ModuleStep, ...],
    keys: dict[_KeyId, tuple[Masked, _Match]],
) -> Address:
    # Type, name and module names are configuration and never masked by
    # value; only an instance key can be.
    module = tuple((name, _shown_key(key, keys)) for name, key in path)
    index = _shown_key(entry.index, keys)

    masked = isinstance(index, Masked) or any(isinstance(k, Masked) for _, k in module)

    # The plan's own string where nothing in it is masked, so an address
    # reads exactly as the tool printed it.
    full = (
        _format_address(module, entry.mode, entry.type, entry.name, index)
        if masked
        else entry.address
    )

    return Address(
        module=module,
        mode=entry.mode,
        type=entry.type,
        name=entry.name,
        index=index,
        full=full,
    )


def _note_instance_keys(
    address: Address,
    keys: dict[_KeyId, tuple[Masked, _Match]],
    secrets: _Secrets,
) -> None:
    matches = dict(keys.values())

    for key in [key for _, key in address.module] + [address.index]:
        if isinstance(key, Masked):
            match = matches[key]
            secrets.note(address.full, "instance key", (key,), match.rule, match)


_QUOTE_ESCAPES = {"\n": "\\n", "\r": "\\r", "\t": "\\t", '"': '\\"', "\\": "\\\\"}


def _hcl_quote(text: str) -> str:
    """``text`` as an HCL quoted string: the inverse of :func:`_hcl_string`."""
    out = ['"']

    for pos, char in enumerate(text):
        if char in _QUOTE_ESCAPES:
            out.append(_QUOTE_ESCAPES[char])

        elif char in "$%" and text.startswith("{", pos + 1):
            out.append(char + char)

        elif not char.isprintable():
            code = ord(char)
            out.append(f"\\u{code:04x}" if code < 0x10000 else f"\\U{code:08x}")

        else:
            out.append(char)

    out.append('"')

    return "".join(out)


def _key_text(key: str | int | None) -> str:
    # A masked key is bare, so it never reads as a plan key spelling the
    # same text, which is always quoted.
    if key is None:
        return ""

    if isinstance(key, Masked | int):
        return f"[{key}]"

    return f"[{_hcl_quote(key)}]"


def _format_address(
    module: tuple[ModuleStep, ...],
    mode: str,
    type_: str,
    name: str,
    index: str | int | None,
) -> str:
    """An address in the tools' own form, built from its parts."""
    steps = [f"module.{call}{_key_text(key)}" for call, key in module]
    prefix = "" if mode == "managed" else f"{mode}."
    steps.append(f"{prefix}{type_}.{name}{_key_text(index)}")

    return ".".join(steps)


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


def _is_blank(value: Any) -> bool:
    """Whether ``value`` is null, ``""``, ``[]``, ``{}``, or a container of
    nothing else, at any depth: what every view leaves out."""
    if isinstance(value, dict):
        return all(_is_blank(item) for item in value.values())

    if isinstance(value, list):
        return all(_is_blank(item) for item in value)

    return value is None or value == ""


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
        # masked, so a length mismatch masks the list, unless no mark in it
        # is true: then it says nothing is sensitive.
        return len(marks) != len(value) and _any_true(marks)

    if isinstance(marks, dict) and isinstance(value, dict):
        return False

    # Marks and value disagree in shape: mask everything under a mark that
    # holds any true, rather than guess which part it meant.
    return value is not _MISSING and _any_true(marks)


def _marked_leaves(
    value: Any,
    marks: Any,
    path: tuple[str | int, ...] = (),
    containers: bool = True,
) -> Iterator[tuple[Any, tuple[str | int, ...]]]:
    """Every leaf of ``value`` the by-value rule collects, with the mark's path.

    Everything the by-mark rule masks is collected, unless ``containers`` is
    false: then a container the by-mark rule masks whole (a mark of
    ``true``, or marks whose shape disagrees with it) collects nothing, and
    only a masked scalar is collected. Outputs are read that way. A
    whole-marked output is derived from sensitive sources elsewhere in the
    plan, which are collected where they are, and collecting an output
    holding a whole config map would make every name, size and key in it a
    secret. A resource's provider marks and a sensitive variable can be the
    only place a secret appears, so they collect everything they mask.
    """
    if _masks_whole(value, marks):
        if containers or not isinstance(value, dict | list):
            for leaf in _leaves(value):
                yield leaf, path

    elif isinstance(marks, dict) and isinstance(value, dict):
        for key, sub in marks.items():
            if key in value:
                yield from _marked_leaves(value[key], sub, (*path, key), containers)

    elif isinstance(marks, list) and isinstance(value, list):
        # Of different lengths only when no mark is true (_masks_whole).
        for i, (item, sub) in enumerate(zip(value, marks, strict=False)):
            yield from _marked_leaves(item, sub, (*path, i), containers)


class _Found(NamedTuple):
    """Where a value was collected: the config, and a resource_changes
    index or a name in it."""

    config: str
    ref: int | str
    side: str
    path: tuple[str | int, ...] = ()


class _Match(NamedTuple):
    rule: Rule
    found: list[_Found]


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
    config: str,
    secrets: _Secrets,
    root: _RawModule,
    values: dict[str, _RawVariableValue],
) -> None:
    """Collect root variables' values and every declared default, if sensitive.

    Both tools put ``sensitive`` on the declaration under ``configuration``;
    the values given for a run are in the plan's top-level ``variables``.
    Module variables' values are not in the plan, so only their defaults are.
    """
    for key, decl in root.variables.items():
        if decl.sensitive and key in values:
            found = _Found(config, f"var.{key}", "value")
            secrets.add_marked(values[key].value, True, found)

    stack: list[tuple[str, _RawModule]] = [("", root)]

    while stack:
        prefix, module = stack.pop()

        for key, decl in module.variables.items():
            if decl.sensitive and "default" in decl.model_fields_set:
                found = _Found(config, f"{prefix}var.{key}", "default")
                secrets.add_marked(decl.default, True, found)

        stack.extend(
            (f"{prefix}module.{call_name}.", call.module)
            for call_name, call in module.module_calls.items()
            if call.module
        )


class _Secrets:
    """The values collected for the by-value rule, and both rules applied.

    Each collected value keeps every place it was found, in every config
    of the run, so a mask can say where its secret came from. ``items``
    names each config's resource_changes entries once their addresses are
    built; ``notes`` gathers a :class:`MaskNote` for every mask applied in
    the config being built, which :meth:`start` names.
    """

    def __init__(self) -> None:
        self._strings: dict[str, list[_Found]] = {}
        self._substrings: dict[str, list[_Found]] = {}
        self._numbers: dict[Decimal, list[_Found]] = {}
        self.items: dict[str, list[str]] = {}
        self.notes: list[MaskNote] = []
        self._config = ""
        self._item = ""
        self._attributes = False
        self._side = "after"
        self._mask = MASKED
        self._quiet = False
        self.unchanged: list[tuple[str | int, ...]] = []
        self.list_pairs: list[ListPairs] = []

    def start(self, config: str) -> None:
        """Begin masking ``config``: its notes start empty."""
        self._config = config
        self.notes = []

    def add_marked(
        self, value: Any, marks: Any, found: _Found, containers: bool = True
    ) -> None:
        for leaf, path in _marked_leaves(value, marks, containers=containers):
            self._add(leaf, found._replace(path=path))

    def _add(self, leaf: Any, found: _Found) -> None:
        # Only numbers and strings are kept, so a boolean (one bit, and every
        # plan is full of them) or a null is never collected; the mark still
        # masks it where it is marked.
        number = _number(leaf)

        if number is not None:
            text = _plain(number)

            if sum(char.isdigit() for char in text) >= MIN_NUMBER_DIGITS:
                _remember(self._numbers, number, found)

                if substring_eligible(text):
                    _remember(self._substrings, text, found)

        # The empty string discloses nothing either.
        if isinstance(leaf, str) and leaf:
            _remember(self._strings, leaf, found)

            if substring_eligible(leaf):
                _remember(self._substrings, leaf, found)

    def matches(self, leaf: Any) -> _Match | None:
        """The rule and the secret that mask ``leaf`` as a value, if any."""
        return self._match(leaf, substring=True)

    def matches_exact(self, leaf: Any) -> _Match | None:
        """As :meth:`matches`, for a leaf equal to a collected value only."""
        return self._match(leaf, substring=False)

    def _match(self, leaf: Any, substring: bool) -> _Match | None:
        # A boolean leaf is never masked by value, even by a secret string
        # that spells one.
        if leaf is None or isinstance(leaf, bool):
            return None

        number = _number(leaf)

        if number is not None and number in self._numbers:
            return _Match(Rule.EXACT, self._numbers[number])

        text = leaf if isinstance(leaf, str) else repr(leaf)

        if text in self._strings:
            return _Match(Rule.EXACT, self._strings[text])

        if substring:
            for secret, found in self._substrings.items():
                if secret in text:
                    return _Match(Rule.SUBSTRING, found)

        return None

    def scrub(self, text: str, item: str, part: MaskPart) -> str:
        """``text`` whole, or :data:`MASKED` if a secret matches it."""
        match = self.matches(text)

        if not match:
            return text

        self.note(item, part, (), match.rule, match)

        return MASKED

    def note(
        self,
        item: str,
        part: MaskPart,
        path: tuple[str | int, ...],
        rule: Rule,
        match: _Match | None = None,
    ) -> None:
        if self._quiet:
            return

        source = self._origin(match.found[0]) if match else None

        # Places, not sides: a value both before and after at one path is
        # one place.
        more = len({(f.config, f.ref, f.path) for f in match.found}) - 1 if match else 0

        note = MaskNote(
            item=item, part=part, path=path, rule=rule, source=source, more=more
        )

        # A place masked on both sides is one place, noted once; only a
        # place the before side alone masks adds a note.
        if self._side == "before" and note in self.notes:
            return

        self.notes.append(note)

    def _origin(self, found: _Found) -> Origin:
        # A resource's first step is an attribute name, from its schema; any
        # deeper key is data, so one the by-value rule matches is masked.
        resource = isinstance(found.ref, int)
        item = (
            self.items[found.config][found.ref]
            if isinstance(found.ref, int)
            else found.ref
        )

        path = tuple(
            MASKED
            if isinstance(step, str)
            and not (resource and i == 0)
            and self.matches(step)
            else step
            for i, step in enumerate(found.path)
        )

        config = None if found.config == self._config else found.config

        return Origin(item=item, side=found.side, path=path, config=config)

    def _key_names(
        self, keys: Iterable[str], path: tuple[str | int, ...], other: _Other
    ) -> dict[str, str]:
        """Each key's shown name: itself, or ``<masked>#n`` if it matches.

        Masked keys are numbered in the sorted order of the originals, so
        ``after`` and ``after_unknown`` name the same key the same way, and
        two masked keys in one map stay two entries. On the before side, a
        key the paired after map holds too takes the after side's name, so
        the diff pairs it with itself; only the keys before alone holds are
        numbered, among themselves. A resource's own attribute names are
        never masked: they come from its schema.
        """
        attributes = self._attributes and not path
        shared = {} if attributes else _after_names(other, self.matches)
        names: dict[str, str] = {}
        count = 0

        for key in sorted(keys):
            match = None if attributes else self.matches(key)

            if match:
                name = shared.get(key)

                if name is None:
                    count += 1
                    name = Masked(f"{self._mask}#{count}")

                names[key] = name
                self.note(self._item, "key", (*path, name), match.rule, match)

            else:
                names[key] = key

        return names

    def view(
        self,
        value: Any,
        marks: Any,
        unknown: Any,
        item: str,
        attributes: bool = False,
        side: str = "after",
        other: tuple[Any, Any, Any] | None = None,
    ) -> tuple[Any, Any]:
        """The masked value and its ``after_unknown``, built in one walk.

        Every ``after_unknown`` leaf becomes a bool, and a subtree under a
        mask is a single bool, so keys of a sensitive map that is still
        unknown never show. ``item`` names what the masks are noted against;
        ``attributes`` says the top level is a resource's attributes, and
        ``side`` which side of the change ``value`` is. ``other`` is the
        after side's raw value, raw ``after_unknown`` and masked view, for
        the before side: a key both sides hold takes one name, and
        :attr:`unchanged` collects each path masked on both sides whose two
        values are equal, in the diff's coordinates (after's index for a
        list element paired as :func:`pair_elements` pairs it), and
        :attr:`list_pairs` the unchanged pairs of each list with no
        pairing key.
        """
        self.unchanged = []
        self.list_pairs = []
        self._item, self._attributes, self._side = item, attributes, side
        self._mask = MASKED_OLD if side == "before" else MASKED
        top = None if other is None else _OtherSide(other[0], other[1], other[2], ())
        masked, unknown_view = self._view(value, marks, unknown, (), top)
        self._side = "after"
        self._mask = MASKED

        return (None if masked is _MISSING else masked), unknown_view

    def _view(
        self,
        value: Any,
        marks: Any,
        unknown: Any,
        path: tuple[str | int, ...],
        other: _Other = None,
    ) -> tuple[Any, Any]:
        if _masks_whole(value, marks):
            if value is _MISSING:
                return _MISSING, _any_true(unknown)

            # An empty value has nothing to hide, so it is kept as it is and
            # not noted; every view leaves it out. A container of empties
            # becomes an empty one of its kind, so none of its keys reach
            # the model.
            if _is_blank(value):
                empty = type(value)() if isinstance(value, dict | list) else value

                return empty, _any_true(unknown)

            self.note(self._item, "value", path, Rule.MARK)
            self._compare(value, other, path)

            return self._mask, _any_true(unknown)

        if isinstance(value, dict) or (value is _MISSING and isinstance(unknown, dict)):
            return self._view_map(value, marks, unknown, path, other)

        if isinstance(value, list) or (value is _MISSING and isinstance(unknown, list)):
            return self._view_list(value, marks, unknown, path, other)

        if value is not _MISSING:
            match = self.matches(value)

            if match:
                self.note(self._item, "value", path, match.rule, match)
                self._compare(value, other, path)
                value = self._mask

        return value, _any_true(unknown)

    def _compare(self, value: Any, other: _Other, path: tuple[str | int, ...]) -> None:
        """Note the pair unchanged when the after side masks an equal value.

        Only the result leaves: the real values are compared here, where
        both are in hand, and neither is kept. The path noted is the
        diff's, which ``other`` carries.
        """
        if other is None or not isinstance(other.masked, Masked):
            return

        if _same_json(value, other.value):
            self.unchanged.append(other.path)

    def _view_map(
        self,
        value: Any,
        marks: Any,
        unknown: Any,
        path: tuple[str | int, ...],
        other: _Other = None,
    ) -> tuple[Any, Any]:
        values = value if isinstance(value, dict) else {}
        unknowns = unknown if isinstance(unknown, dict) else {}
        sub_marks = marks if isinstance(marks, dict) else {}

        out_value: dict[str, Any] = {}
        out_unknown: dict[str, Any] = {}

        names = self._key_names(values.keys() | unknowns.keys(), path, other)

        for key, name in names.items():
            sub_value, sub_unknown = self._view(
                values.get(key, _MISSING),
                sub_marks.get(key),
                unknowns.get(key),
                (*path, name),
                _other_key(other, key, name),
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

    def _view_list(
        self,
        value: Any,
        marks: Any,
        unknown: Any,
        path: tuple[str | int, ...],
        other: _Other = None,
    ) -> tuple[Any, Any]:
        values = value if isinstance(value, list) else []
        unknowns = unknown if isinstance(unknown, list) else []
        sub_marks = marks if isinstance(marks, list) else []

        out_value: list[Any] = []
        out_unknown: list[Any] = []
        pairs = self._pairs(values, sub_marks, path, other)

        for i in range(max(len(values), len(unknowns))):
            sub_value, sub_unknown = self._view(
                values[i] if i < len(values) else _MISSING,
                sub_marks[i] if i < len(sub_marks) else None,
                unknowns[i] if i < len(unknowns) else None,
                (*path, i),
                _other_index(other, pairs.get(i)),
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

    def _pairs(
        self,
        values: list[Any],
        marks: list[Any],
        path: tuple[str | int, ...],
        other: _Other,
    ) -> dict[int, int]:
        """Which after element each before element pairs with, as the diff
        pairs them: by :func:`pair_elements` over the two masked lists.

        The before side's masked elements are drafted quietly for it, with
        no note and no comparison, then built for real against their pairs.
        A list the diff cannot pair by key is paired by :func:`_equal_pairs`
        instead, and its :func:`unchanged_pairs` are recorded in
        :attr:`list_pairs`: the diff shows such a list's elements whole,
        and leaves out exactly the pairs recorded.
        """
        if other is None or not isinstance(other.masked, list) or not values:
            return {}

        quiet, self._quiet = self._quiet, True
        drafts = [
            self._view(item, marks[i] if i < len(marks) else None, None, (*path, i))[0]
            for i, item in enumerate(values)
        ]
        self._quiet = quiet

        key, pairs = pair_elements(drafts, other.masked)

        if key is not None or not isinstance(other.value, list):
            return pairs

        pairs = _equal_pairs(values, other.value)
        kept = unchanged_pairs(values, other.value, other.unknown)

        if kept:
            self.list_pairs.append(ListPairs(path=other.path, pairs=kept))

        return pairs


class _OtherSide(NamedTuple):
    """The after side where the before side's walk stands: its raw value
    and raw ``after_unknown``, its masked view, and the diff's path."""

    value: Any
    unknown: Any
    masked: Any
    path: tuple[str | int, ...]


# None where there is no after side paired with this place.
_Other = _OtherSide | None


def _after_names(other: _Other, matches: Any) -> dict[str, Masked]:
    """The masked key names the after view gave the map ``other`` stands on.

    They are rebuilt the way the after view built them: numbered in the
    sorted order of the keys of its value and its ``after_unknown``.
    """
    if other is None or not isinstance(other.masked, dict):
        return {}

    keys = set(other.value) if isinstance(other.value, dict) else set()

    if isinstance(other.unknown, dict):
        keys |= other.unknown.keys()

    names: dict[str, Masked] = {}

    for key in sorted(keys):
        if matches(key):
            names[key] = Masked(f"{MASK_NEW}#{len(names) + 1}")

    return names


def _other_key(other: _Other, key: str, name: str) -> _Other:
    # A key the after map does not hold, or a map after masks or replaces
    # whole, has no pair to compare with.
    if (
        other is None
        or not isinstance(other.value, dict)
        or not isinstance(other.masked, dict)
        or key not in other.value
    ):
        return None

    unknown = other.unknown.get(key) if isinstance(other.unknown, dict) else None

    return _OtherSide(
        other.value[key], unknown, other.masked.get(name), (*other.path, name)
    )


def _other_index(other: _Other, j: int | None) -> _Other:
    if other is None or j is None:
        return None

    unknowns = other.unknown if isinstance(other.unknown, list) else []
    unknown = unknowns[j] if j < len(unknowns) else None

    return _OtherSide(other.value[j], unknown, other.masked[j], (*other.path, j))


# --- list pairing: shared with the diff ------------------------------------

# List elements are paired by the first of these every element carries.
PAIRING_KEYS = ("label", "name", "id")


def pairing_key(before: list[Any], after: list[Any]) -> str | None:
    """The key two masked lists' elements pair by, or None if they cannot
    pair: every element must be a map holding it, with a value that is a
    plain string or number, unique on each side and never masked."""
    items = before + after

    if not items or not all(isinstance(item, dict) for item in items):
        return None

    for name in PAIRING_KEYS:
        if not all(_pairable(item.get(name)) for item in items):
            continue

        for side in (before, after):
            values = [item[name] for item in side]

            if len(set(values)) != len(values):
                break

        else:
            return name

    return None


def _pairable(value: Any) -> bool:
    # A masked value pairs with every other masked value, so it cannot pair.
    if isinstance(value, Masked | bool):
        return False

    return isinstance(value, str | int | float)


def pair_elements(
    before: list[Any], after: list[Any]
) -> tuple[str | None, dict[int, int]]:
    """How the diff pairs two masked lists: the key, and each paired
    before index's after index.

    Elements pair by :func:`pairing_key`. An element whose own key changed
    has no pair by key; one left unpaired on each side at the same index is
    the same element, as Terraform pairs a list's elements by index. Lists
    with no pairing key pair nothing.
    """
    key = pairing_key(before, after)

    if key is None:
        return None, {}

    news = {item[key]: j for j, item in enumerate(after)}
    olds = {item[key] for item in before}
    unpaired = {j for name, j in news.items() if name not in olds}
    pairs: dict[int, int] = {}

    for i, item in enumerate(before):
        if item[key] in news:
            pairs[i] = news[item[key]]

        elif i in unpaired:
            pairs[i] = i

    return key, pairs


def _equal_pairs(before: list[Any], after: list[Any]) -> dict[int, int]:
    """Each before element's equal after element, by real value, one for one.

    For a list with no pairing key: an element pairs only with an equal
    one, never by index, so two different elements are never taken for
    one. Equal elements pair as a multiset, in order, so of two equal
    copies before and one after, one copy is left unpaired. The values are
    compared here and only the indexes leave.
    """
    free: dict[str, list[int]] = {}

    for j, item in enumerate(after):
        free.setdefault(_json_text(item), []).append(j)

    pairs: dict[int, int] = {}

    for i, item in enumerate(before):
        slots = free.get(_json_text(item))

        if slots:
            pairs[i] = slots.pop(0)

    return pairs


def unchanged_pairs(
    before: list[Any], after: list[Any], unknown: Any
) -> tuple[tuple[int, int], ...]:
    """The unchanged element pairs of two lists with no pairing key: each
    before index and the after index of the element it equals, as
    :func:`_equal_pairs` pairs them, where nothing in that after element is
    ``unknown`` until apply. Only the indexes leave.

    The one rule for keeping an element of such a list out of the diff. The
    model calls it on the real values and records the result in
    :class:`ListPairs`; the diff calls it on the masked values only for a
    change the model did not build.
    """
    unknowns = unknown if isinstance(unknown, list) else []

    # An element with a part still unknown changes, whatever its known
    # parts say.
    return tuple(
        (i, j)
        for i, j in _equal_pairs(before, after).items()
        if not (j < len(unknowns) and _any_true(unknowns[j]))
    )


def _json_text(value: Any) -> str:
    # As JSON, so true and 1, or 1 and 1.0, are not taken for the same.
    return json.dumps(value, sort_keys=True)


def _same_json(a: Any, b: Any) -> bool:
    return _json_text(a) == _json_text(b)


def _remember(table: dict[Any, list[_Found]], key: Any, found: _Found) -> None:
    places = table.setdefault(key, [])

    if found not in places:
        places.append(found)
