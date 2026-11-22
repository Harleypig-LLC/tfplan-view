"""Resolve SOURCE arguments into named plans, and load them.

Nothing here writes plan data anywhere: plans hold secrets in plain text.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FAILED_MARKER = "!"
PLAN_SUFFIX = ".json"
FAILED_SUFFIX = ".failed"

# A saved plan (`terraform plan -out=...`) is a zip archive.
ZIP_SIGNATURE = b"PK\x03\x04"
CONVERT_HINT = "convert it with `terraform show -json PLANFILE > PLAN.json`"


class UsageError(Exception):
    """A SOURCE argument is malformed, or the set of names is inconsistent."""


class InputError(Exception):
    """A plan or directory cannot be read, or is not a plan."""


@dataclass(frozen=True)
class Source:
    """One named config: a plan file to read, or a config that failed to plan."""

    name: str
    path: Path | None

    @property
    def failed(self) -> bool:
        return self.path is None


@dataclass(frozen=True)
class Plan:
    """A loaded source. ``data`` is None when the config failed to plan."""

    name: str
    data: dict[str, Any] | None

    @property
    def failed(self) -> bool:
        return self.data is None


def parse_source(arg: str) -> list[Source]:
    """Turn one SOURCE argument into the sources it names.

    ``NAME=PATH`` and ``NAME=!`` name one source each; anything without an
    ``=`` is a directory, resolved by reading it. Raises UsageError for a
    malformed argument and InputError for a directory that cannot be read.
    """
    if "=" in arg:
        name, _, target = arg.partition("=")

        if not name:
            raise UsageError(f"{arg!r}: NAME is empty")

        if not target:
            raise UsageError(f"{arg!r}: PATH is empty (use NAME=! for a failure)")

        if target == FAILED_MARKER:
            return [Source(name, None)]

        return [Source(name, Path(target))]

    return _scan_dir(Path(arg))


def _scan_dir(directory: Path) -> list[Source]:
    if not directory.is_dir():
        raise InputError(f"{directory}: not a directory")

    plans: dict[str, Path] = {}
    failures: set[str] = set()

    try:
        entries = sorted(directory.iterdir())
    except OSError as exc:
        raise InputError(f"{directory}: {exc.strerror}") from exc

    for entry in entries:
        if entry.suffix == PLAN_SUFFIX and entry.is_file():
            plans[entry.stem] = entry

        elif entry.suffix == FAILED_SUFFIX:
            failures.add(entry.stem)

    both = sorted(plans.keys() & failures)

    if both:
        raise InputError(
            f"{directory}: both a plan and a failure marker for {', '.join(both)}"
        )

    # An empty directory would otherwise render as "no changes anywhere".
    if not plans and not failures:
        raise InputError(
            f"{directory}: no <name>{PLAN_SUFFIX} or <name>{FAILED_SUFFIX} entries"
        )

    sources = [Source(name, path) for name, path in plans.items()]
    sources += [Source(name, None) for name in failures]

    return sorted(sources, key=lambda s: s.name)


def resolve_sources(args: list[str]) -> list[Source]:
    """Resolve every SOURCE argument, refusing a name given twice."""
    sources = [source for arg in args for source in parse_source(arg)]

    seen: set[str] = set()

    for source in sources:
        if source.name in seen:
            raise UsageError(f"config name {source.name!r} given more than once")

        seen.add(source.name)

    return sources


def load_plan(source: Source) -> Plan:
    """Read one source's plan JSON. Raises InputError if it is not a plan."""
    if source.path is None:
        return Plan(source.name, None)

    try:
        raw = source.path.read_bytes()
    except OSError as exc:
        raise InputError(f"{source.name}: {source.path}: {exc.strerror}") from exc

    if raw.startswith(ZIP_SIGNATURE):
        raise InputError(
            f"{source.name}: {source.path}: a saved plan file, not plan JSON; "
            f"{CONVERT_HINT} (or `tofu show -json`)"
        )

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError(f"{source.name}: {source.path}: not UTF-8 text") from exc

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InputError(
            f"{source.name}: {source.path}: not JSON (line {exc.lineno})"
        ) from exc

    # `terraform show -json` on a plan always carries format_version; a bare
    # list, string or unrelated object is not a plan.
    if not isinstance(data, dict) or "format_version" not in data:
        raise InputError(
            f"{source.name}: {source.path}: not plan JSON from `terraform show -json`"
        )

    return Plan(source.name, data)
