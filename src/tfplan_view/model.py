"""Build the change model every renderer shares, masking secrets as it goes.

This is the only module that reads a raw plan dict, and none escapes it: the
model is built from fresh values that have already been masked, so a renderer
cannot show a sensitive value however it walks what it is given.

Masking runs two rules, and each one alone leaks on real plans:

* **By mark.** A path ``before_sensitive`` / ``after_sensitive`` marks true,
  at any depth, is replaced by :data:`MASK`. So is every value of an output
  whose change or declaration is sensitive.
* **By value.** Every value found at a marked path, and every value and
  default of a root variable declared sensitive, is collected. Any leaf,
  map key or kept string that equals a collected value, or contains a
  collected string of at least :data:`MIN_SUBSTRING` characters, is masked
  too. Plans copy sensitive values into attributes nothing marks (a
  provider's computed ``output`` derived from a sensitive ``input`` is the
  common case), and only this rule catches those copies.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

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


# Module path step: (module call name, its for_each/count key or None).
ModuleStep = tuple[str, str | int | None]


@dataclass(frozen=True)
class Address:
    """A resource address, split into its parts; ``full`` is the string."""

    module: tuple[ModuleStep, ...]
    mode: str
    type: str
    name: str
    index: str | int | None
    full: str


@dataclass(frozen=True)
class Change:
    """One resource change in one config, with every secret already masked.

    ``changed`` names the top-level attributes that differ, for update and
    replace only. ``after_unknown`` mirrors ``after``'s shape with ``True``
    wherever the value is not known until apply (absent from ``after``).
    ``create_before_destroy`` is set for a replace planned ``+/-``.
    ``previous_address`` is set when a ``moved`` block renamed it.
    """

    config: str
    action: Action
    address: Address
    changed: tuple[str, ...]
    before: Any
    after: Any
    after_unknown: Any
    create_before_destroy: bool = False
    previous_address: str | None = None

    @property
    def resource_type(self) -> str:
        return self.address.type


@dataclass(frozen=True)
class OutputChange:
    """One root output change, its values masked like a resource's."""

    config: str
    name: str
    action: Action
    before: Any
    after: Any
    after_unknown: Any
    sensitive: bool


@dataclass(frozen=True)
class ConfigPlan:
    """One config's changes. ``failed`` means it did not plan at all."""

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
        return ConfigPlan(plan.name, failed=True)

    data = plan.data
    _validate(plan.name, data)

    try:
        return _build(plan.name, data)

    # The plan was checked to be one; anything still malformed inside it is
    # reported without echoing what was found.
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise InputError(f"{plan.name}: malformed plan JSON") from exc


def _validate(name: str, data: dict[str, Any]) -> None:
    version = data.get("format_version")
    major = version.split(".", 1)[0] if isinstance(version, str) else None

    if major != str(SUPPORTED_FORMAT_MAJOR):
        raise InputError(
            f"{name}: unsupported plan format_version (need {SUPPORTED_FORMAT_MAJOR}.x)"
        )

    # State JSON carries format_version too; only a plan has these.
    if "resource_changes" not in data and "planned_values" not in data:
        raise InputError(f"{name}: not a plan (no resource_changes or planned_values)")

    for key in ("resource_changes", "output_changes", "configuration"):
        expected = list if key == "resource_changes" else dict

        if key in data and not isinstance(data[key], expected | None):
            raise InputError(f"{name}: malformed plan JSON ({key})")


def _build(name: str, data: dict[str, Any]) -> ConfigPlan:
    resource_changes = data.get("resource_changes") or []
    output_changes = data.get("output_changes") or {}
    root = (data.get("configuration") or {}).get("root_module") or {}

    secrets = _Secrets()

    # Every entry contributes, no-op and read included: a secret held by a
    # resource that is not changing can still be copied into one that is.
    for entry in resource_changes:
        change = entry["change"]
        secrets.add_marked(change.get("before"), change.get("before_sensitive"))
        secrets.add_marked(change.get("after"), change.get("after_sensitive"))

    declared_outputs = root.get("outputs") or {}
    sensitive_outputs = {
        key for key, decl in declared_outputs.items() if decl.get("sensitive")
    }

    for key, change in output_changes.items():
        before_marks, after_marks = _output_marks(key, change, sensitive_outputs)
        secrets.add_marked(change.get("before"), before_marks)
        secrets.add_marked(change.get("after"), after_marks)

    _add_sensitive_variables(secrets, root, data.get("variables") or {})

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

    return ConfigPlan(name, failed=False, changes=changes, outputs=outputs)


# --- actions ---------------------------------------------------------------

_RESOURCE_ACTIONS: dict[tuple[str, ...], tuple[Action | None, bool]] = {
    ("create",): (Action.CREATE, False),
    ("update",): (Action.UPDATE, False),
    ("delete",): (Action.DELETE, False),
    ("delete", "create"): (Action.REPLACE, False),
    ("create", "delete"): (Action.REPLACE, True),
    ("no-op",): (None, False),
    ("read",): (None, False),
}


def _resource_change(
    config: str, index: int, entry: dict[str, Any], secrets: _Secrets
) -> Change | None:
    change = entry["change"]
    actions = tuple(change["actions"])

    if actions not in _RESOURCE_ACTIONS:
        raise InputError(f"{config}: resource_changes[{index}]: unsupported actions")

    action, create_first = _RESOURCE_ACTIONS[actions]
    previous = entry.get("previous_address")

    if action is None:
        if actions != ("no-op",) or not previous:
            return None

        action = Action.MOVE

    raw_before = change.get("before")
    raw_after = change.get("after")
    raw_unknown = change.get("after_unknown")

    changed: tuple[str, ...] = ()

    if action in (Action.UPDATE, Action.REPLACE):
        changed = tuple(
            secrets.scrub_text(key)
            for key in _changed_keys(raw_before, raw_after, raw_unknown)
        )

    return Change(
        config=config,
        action=action,
        address=_address(entry, secrets),
        changed=changed,
        before=secrets.mask(raw_before, change.get("before_sensitive")),
        after=secrets.mask(raw_after, change.get("after_sensitive")),
        after_unknown=secrets.scrub_keys(raw_unknown),
        create_before_destroy=create_first,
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
    key: str, change: dict[str, Any], sensitive_outputs: set[str]
) -> tuple[Any, Any]:
    # A declared-sensitive output is masked whole, whatever the change marks.
    if key in sensitive_outputs:
        return True, True

    return change.get("before_sensitive"), change.get("after_sensitive")


def _output_change(
    config: str,
    key: str,
    change: dict[str, Any],
    sensitive_outputs: set[str],
    secrets: _Secrets,
) -> OutputChange | None:
    actions = tuple(change["actions"])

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
        before=secrets.mask(change.get("before"), before_marks),
        after=secrets.mask(change.get("after"), after_marks),
        after_unknown=secrets.scrub_keys(change.get("after_unknown")),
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


def _address(entry: dict[str, Any], secrets: _Secrets) -> Address:
    index = entry.get("index")

    if index is not None and not isinstance(index, str | int):
        raise ValueError("resource index is neither a string nor a number")

    module = tuple(
        (secrets.scrub_text(name), _scrub_key(key, secrets))
        for name, key in parse_module_path(entry.get("module_address"))
    )

    return Address(
        module=module,
        mode=entry["mode"],
        type=secrets.scrub_text(entry["type"]),
        name=secrets.scrub_text(entry["name"]),
        index=_scrub_key(index, secrets),
        full=secrets.scrub_text(entry["address"]),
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
    secrets: _Secrets, root: dict[str, Any], values: dict[str, Any]
) -> None:
    """Collect root variables' values and every declared default, if sensitive.

    Both tools put ``sensitive`` on the declaration under ``configuration``;
    the values given for a run are in the plan's top-level ``variables``.
    Module variables' values are not in the plan, so only their defaults are.
    """
    for key, decl in (root.get("variables") or {}).items():
        if decl.get("sensitive"):
            secrets.add_marked((values.get(key) or {}).get("value"), True)

    stack = [root]

    while stack:
        module = stack.pop()

        for decl in (module.get("variables") or {}).values():
            if decl.get("sensitive") and "default" in decl:
                secrets.add_marked(decl["default"], True)

        for call in (module.get("module_calls") or {}).values():
            stack.append(call.get("module") or {})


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
