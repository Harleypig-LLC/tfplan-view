"""The release-tag rule in .github/scripts/image-tags: which image tags a
git tag publishes, and which git tags it refuses."""

import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / ".github" / "scripts" / "image-tags"


def run(tag: str, version: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(SCRIPT), tag, version], capture_output=True, text=True, check=False
    )


@pytest.mark.parametrize(
    ("tag", "version", "tags"),
    [
        ("v1.2.0", "1.2.0", ["1.2.0", "latest"]),
        ("v0.1.0", "0.1.0", ["0.1.0", "latest"]),
        ("v1.2.0-rc1", "1.2.0rc1", ["1.2.0-rc1"]),
        ("v1.2.0rc1", "1.2.0rc1", ["1.2.0rc1"]),
        ("v1.2.0-a3", "1.2.0a3", ["1.2.0-a3"]),
        ("v1.2.0-b2", "1.2.0b2", ["1.2.0-b2"]),
    ],
)
def test_publishes(tag: str, version: str, tags: list[str]) -> None:
    result = run(tag, version)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == tags


@pytest.mark.parametrize(
    ("tag", "version"),
    [
        ("v1.2.1", "1.2.0"),  # a different version
        ("v1.2.0", "1.2.0rc1"),  # stable tag on a pre-release version
        ("v1.2.0-rc1", "1.2.0"),  # rc tag on a stable version
        ("v1.2.0-rc1", "1.2.0rc2"),
        ("v1.2", "1.2"),  # not three parts
        ("1.2.0", "1.2.0"),  # no leading v
        ("v1.2.0-dev1", "1.2.0.dev1"),  # not a publishable pre-release
        ("v1.2.0-rc1;x", "1.2.0rc1"),
    ],
)
def test_refuses(tag: str, version: str) -> None:
    result = run(tag, version)
    assert result.returncode == 1
    assert result.stdout == ""
