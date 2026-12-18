"""The linter images pinned in more than one place: each copy of a pin, in
the workflows and in .pre-commit-config.yaml, names the same tag and digest,
so the commit hooks run what CI runs."""

import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# An image pinned by tag and digest: name:tag@sha256:<64 hex>.
PIN = re.compile(
    r"(?P<name>[a-z0-9][a-z0-9./_-]*):(?P<tag>[\w.-]+)@sha256:(?P<digest>[0-9a-f]{64})"
)


def pinned_files() -> list[Path]:
    return [
        *sorted((ROOT / ".github" / "workflows").glob("*.y*ml")),
        ROOT / ".pre-commit-config.yaml",
    ]


def pins() -> dict[str, dict[str, set[str]]]:
    """Each image name, mapped to each tag@digest it is pinned at, mapped to
    the files that pin it there."""
    found: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))

    for path in pinned_files():
        # A commented-out line pins nothing.
        lines = path.read_text(encoding="utf-8").splitlines()
        live = "\n".join(ln for ln in lines if not ln.lstrip().startswith("#"))

        for match in PIN.finditer(live):
            ref = f"{match['tag']}@sha256:{match['digest']}"
            found[match["name"]][ref].add(path.name)

    return found


def test_every_shared_image_carries_one_pin():
    drift = {name: dict(refs) for name, refs in pins().items() if len(refs) > 1}

    assert drift == {}


def test_the_linters_are_found_in_both_places():
    # Guards the check above against reading nothing: each of these is
    # pinned in a workflow and in the hooks, so each must be seen twice.
    found = pins()

    for name in (
        "rhysd/actionlint",
        "ghcr.io/zizmorcore/zizmor",
        "davidanson/markdownlint-cli2",
        "ghcr.io/hadolint/hadolint",
    ):
        files = set().union(*found[name].values())

        assert ".pre-commit-config.yaml" in files, name
        assert files - {".pre-commit-config.yaml"}, name
