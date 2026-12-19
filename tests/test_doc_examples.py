"""The rendered examples in README.md and docs/ are real output: each is
regenerated from the command the document shows beside it, run against the
fixture plans, and compared with the committed text. Every ```text block in
those documents is either checked here or exempt with its reason."""

import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PLANS = ROOT / "tests" / "fixtures" / "plans"
DOCS = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]


@dataclass(frozen=True)
class Example:
    doc: str
    # The command as the document shows it, whitespace aside; the example
    # is the first ```text block after it.
    shown: str
    # The arguments run, where they differ from what is shown.
    argv: tuple[str, ...] | None = None
    # "whole": the block is the output. "head": its first lines.
    # "excerpt": a run of its lines from anywhere. A string after "grep:"
    # keeps the lines holding it.
    compare: str = "whole"


EXAMPLES = {
    # The README shows the reader's own file names; its prose says the
    # output is the modules fixture, beside a no-change and a failed config.
    "readme-tree": Example(
        "README.md",
        "tfplan-view servers=servers.json domains=domains.json broken=!",
        argv=("servers=modules.json", "domains=no_changes.json", "broken=!"),
    ),
    "output-tree": Example(
        "docs/output.md",
        "tfplan-view --width 80 m=modules.json s=sensitive.json"
        " quiet=no_changes.json broken=!",
    ),
    "output-tree-outputs": Example(
        "docs/output.md",
        "tfplan-view --width 80 --outputs s=sensitive.json",
        compare="head",
    ),
    "output-tree-outputs-only": Example(
        "docs/output.md",
        "tfplan-view --width 80 outs=outputs_only.json",
    ),
    "output-tree-detailed": Example(
        "docs/output.md",
        "tfplan-view --width 80 --detailed m=modules.json",
        compare="head",
    ),
    "output-tree-replace": Example(
        "docs/output.md",
        "--detailed e=every_action.json",
        argv=("--detailed", "e=every_action.json"),
        compare="excerpt",
    ),
    "output-tree-passwords": Example(
        "docs/output.md",
        "--detailed p=password_changes.json",
        argv=("--detailed", "p=password_changes.json"),
        compare="excerpt",
    ),
    "output-table": Example(
        "docs/output.md",
        "tfplan-view --format table --width 80 f=forget_import.json"
        " s=sensitive.json quiet=no_changes.json broken=!",
    ),
    "output-table-grep": Example(
        "docs/output.md",
        "tfplan-view --format table m=modules.json | grep disks",
        compare="grep:disks",
    ),
    "output-table-detailed": Example(
        "docs/output.md",
        "tfplan-view --format table --width 80 --detailed s=sensitive.json",
        compare="head",
    ),
    "secrets-explain-masking": Example(
        "docs/secrets.md",
        "tfplan-view --explain-masking s=ordinary.json",
        compare="excerpt",
    ),
}

# Blocks no command regenerates, by document and first line.
EXEMPT = {
    # Hand-written; --help prints argparse's own usage, wrapped its own way.
    (
        "docs/usage.md",
        "tfplan-view [--format tree|table] [--group config|action] [--detailed]",
    ),
}

FENCE = re.compile(r"^(\s*)(`{3,})(\S*)\s*$")


@dataclass(frozen=True)
class Block:
    before: str
    body: str


def normalize(text: str) -> str:
    return " ".join(text.replace("`", " ").split())


def text_blocks(path: Path) -> list[Block]:
    """Each ```text block in a document, its indent removed, with everything
    between it and the previous one: prose and any other fenced block."""
    blocks = []
    before: list[str] = []
    body: list[str] | None = None
    indent, ticks, info = "", "", ""

    for line in path.read_text(encoding="utf-8").splitlines():
        fence = FENCE.match(line)

        if body is None and fence:
            body = []
            indent, ticks, info = fence.groups()

        elif body is not None and fence and fence[2].startswith(ticks) and not fence[3]:
            if info == "text":
                blocks.append(Block("\n".join(before), "".join(f"{b}\n" for b in body)))
                before = []

            else:
                before.extend(body)

            body = None

        elif body is not None:
            body.append(line.removeprefix(indent))

        else:
            before.append(line)

    return blocks


def locate(example: Example) -> Block:
    shown = normalize(example.shown)

    for block in text_blocks(ROOT / example.doc):
        if shown in normalize(block.before):
            return block

    pytest.fail(f"{example.doc} no longer shows `{example.shown}` before an example")


def regenerate(example: Example) -> str:
    argv = example.argv

    if argv is None:
        argv = tuple(shlex.split(example.shown.split(" | ")[0])[1:])

    # The glyphs fall back to ASCII where stdout cannot encode them, so the
    # encoding is fixed rather than taken from the caller's locale.
    result = subprocess.run(
        [sys.executable, "-m", "tfplan_view", *argv],
        cwd=PLANS,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert result.returncode == 0, result.stderr

    return result.stdout


def is_run_within(part: list[str], whole: list[str]) -> bool:
    return any(
        whole[i : i + len(part)] == part for i in range(len(whole) - len(part) + 1)
    )


@pytest.mark.parametrize("example", EXAMPLES.values(), ids=EXAMPLES.keys())
def test_the_example_is_the_commands_output(example):
    committed = locate(example).body
    output = regenerate(example)
    lines = output.splitlines(keepends=True)

    if example.compare == "head":
        output = "".join(lines[: committed.count("\n")])

    elif example.compare == "excerpt":
        assert is_run_within(committed.splitlines(keepends=True), lines), output
        return

    elif example.compare.startswith("grep:"):
        needle = example.compare.removeprefix("grep:")
        output = "".join(line for line in lines if needle in line)

    assert committed == output


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: p.relative_to(ROOT).as_posix())
def test_every_example_is_checked_or_exempt(doc):
    name = doc.relative_to(ROOT).as_posix()
    checked = {locate(e).body for e in EXAMPLES.values() if e.doc == name}

    unchecked = [
        block.body.partition("\n")[0]
        for block in text_blocks(doc)
        if block.body not in checked
        and (name, block.body.partition("\n")[0]) not in EXEMPT
    ]

    assert not unchecked, f"{name}: no command checks these examples"
