"""The Markdown wrap check in .github/scripts/prose-wrap: which lines over
78 columns it reports, and which it exempts."""

import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / ".github" / "scripts" / "prose-wrap"

LONG = " ".join(["word"] * 20)  # 99 columns


def run(tmp_path: Path, text: str) -> subprocess.CompletedProcess[str]:
    path = tmp_path / "doc.md"
    path.write_text(text, encoding="utf-8")

    return subprocess.run(
        [str(SCRIPT), str(path)], capture_output=True, text=True, check=False
    )


def test_a_long_prose_line_fails(tmp_path):
    result = run(tmp_path, f"# Title\n\n{LONG}\n")

    assert result.returncode == 1
    assert result.stdout.endswith("doc.md:3: 99 columns\n")


def test_78_columns_pass_and_79_fail(tmp_path):
    assert run(tmp_path, "a " * 38 + "bc\n").returncode == 0
    assert run(tmp_path, "a " * 38 + "bcd\n").returncode == 1


def test_width_is_characters_not_bytes(tmp_path):
    # 78 characters, more than 78 bytes.
    assert run(tmp_path, "é " * 38 + "éé\n").returncode == 0


@pytest.mark.parametrize(
    "text",
    [
        f"```sh\n{LONG}\n```\n",
        f"~~~~\n{LONG}\n```\n{LONG}\n~~~~\n",
        f"| {LONG} |\n",
        f"[ref]: https://example.com/{'x' * 80} title words\n",
        f"## {LONG}\n",
        f"- https://example.com/{'x' * 80}\n",
        f"> {'x' * 90}\n",
        f"---\ntitle: {LONG}\n---\n\nShort.\n",
    ],
    ids=[
        "fence",
        "nested-fence",
        "table",
        "link-def",
        "heading",
        "one-word-list",
        "one-word-quote",
        "front-matter",
    ],
)
def test_exempt_lines_pass(tmp_path, text):
    assert run(tmp_path, text).returncode == 0


def test_prose_after_a_fence_is_checked(tmp_path):
    result = run(tmp_path, f"```\ncode\n```\n\n{LONG}\n")

    assert result.returncode == 1
    assert "doc.md:5:" in result.stdout
