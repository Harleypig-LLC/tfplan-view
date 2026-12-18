"""docs/CI.md is generated from the workflow files and carries a digest of
each one: the first 16 hex digits of the file's sha256. A workflow edit
without a regeneration leaves the page's digest behind, which fails here."""

import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"

# A workflow's heading, then the first digest line after it.
ENTRY = re.compile(
    r"^### [^\n]* \(`(?P<file>[^`]+)`\)$.*?"
    r"^File digest: `sha256:(?P<digest>[0-9a-f]+)`$",
    re.MULTILINE | re.DOTALL,
)


def page_digests() -> dict[str, str]:
    page = (ROOT / "docs" / "CI.md").read_text(encoding="utf-8")

    return {m["file"]: m["digest"] for m in ENTRY.finditer(page)}


def test_every_workflow_is_on_the_page():
    on_disk = {p.name for p in WORKFLOWS.glob("*.y*ml")}

    assert on_disk
    assert set(page_digests()) == on_disk


def test_each_digest_matches_its_workflow():
    for name, digest in page_digests().items():
        actual = hashlib.sha256((WORKFLOWS / name).read_bytes()).hexdigest()

        assert actual.startswith(digest), (
            f"docs/CI.md is stale for {name}: regenerate it"
        )
