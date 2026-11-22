"""Command-line entry point: parse arguments, resolve and load the plans."""

from __future__ import annotations

import argparse
import io
import os
import shutil
import sys
from collections.abc import Sequence

from tfplan_view import __version__
from tfplan_view.model import load_config
from tfplan_view.render_table import UNICODE_TABLE_GLYPHS, render_table
from tfplan_view.render_tree import DEFAULT_WIDTH, UNICODE_GLYPHS, render_tree
from tfplan_view.sources import InputError, UsageError, resolve_sources

EXIT_OK = 0
EXIT_INPUT = 1
EXIT_USAGE = 2

PROG = "tfplan-view"

SOURCE_HELP = """\
SOURCE is one of:
  NAME=PATH   plan JSON from `terraform show -json` (or `tofu show -json`)
  NAME=!      that config failed to plan (rendered as failed, never as clean)
  DIR         each DIR/<name>.json is a plan; DIR/<name>.failed marks a failure

Every plan is the JSON `show -json` prints, not the saved plan file from
`terraform plan -out=tfplan`. Convert one first:
  terraform show -json tfplan > tfplan.json   (or: tofu show -json tfplan)

exit status:
  0  rendered
  1  unreadable or invalid input
  2  usage error

Plans hold secrets in plain text. Keep them private, and delete them once
rendered; tfplan-view only reads them.
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description="Render a compact, grouped view of one or more "
        "Terraform/OpenTofu plans.",
        epilog=SOURCE_HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    parser.add_argument(
        "--format",
        choices=("tree", "table"),
        default="tree",
        help="output layout (default: %(default)s)",
    )

    parser.add_argument(
        "--group",
        choices=("config", "action"),
        default="config",
        help="group by config then action, or action then config "
        "(default: %(default)s)",
    )

    parser.add_argument(
        "--detailed",
        action="store_true",
        help="show the known planned values under each resource",
    )

    parser.add_argument(
        "--interactive",
        action="store_true",
        help="open the interactive interface (needs the `tui` extra)",
    )

    parser.add_argument(
        "--no-color",
        action="store_true",
        help="do not colour the output",
    )

    parser.add_argument(
        "--ascii",
        action="store_true",
        help="draw the tree or the table with ASCII characters instead of box drawing",
    )

    parser.add_argument(
        "--no-wrap",
        action="store_true",
        help="never wrap to the terminal's width, so each table row is one "
        "line (for grep)",
    )

    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )

    parser.add_argument("sources", nargs="+", metavar="SOURCE", help="a plan to show")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return its exit status."""
    parser = build_parser()

    # argparse itself exits 2 on a usage error, which is the contract's code.
    args = parser.parse_args(argv)

    # Refused before any plan is read, so an unbuilt output is a usage error
    # whatever the sources are.
    if args.interactive:
        print(f"{PROG}: --interactive is not implemented yet (#8)", file=sys.stderr)
        return EXIT_USAGE

    try:
        sources = resolve_sources(args.sources)
    except UsageError as exc:
        parser.print_usage(sys.stderr)
        print(f"{PROG}: error: {exc}", file=sys.stderr)
        return EXIT_USAGE

    except InputError as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return EXIT_INPUT

    try:
        configs = [load_config(source) for source in sources]
    except InputError as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return EXIT_INPUT

    out = sys.stdout
    glyphs = UNICODE_TABLE_GLYPHS if args.format == "table" else "".join(UNICODE_GLYPHS)
    unicode_ok = can_encode(out, glyphs)

    # Plan text the stream cannot encode is written as backslash escapes
    # rather than raising UnicodeEncodeError partway through the tree.
    if isinstance(out, io.TextIOWrapper):
        out.reconfigure(errors="backslashreplace")

    width = None if args.no_wrap else output_width()
    options = {
        "group": args.group,
        "detailed": args.detailed,
        "color": use_color(args.no_color),
        "ascii": args.ascii or not unicode_ok,
    }

    if args.format == "table":
        text = render_table(configs, width=width, **options)

    else:
        # The tree takes no "no width"; one no line can reach is the same.
        text = render_tree(configs, width=width or sys.maxsize, **options)

    try:
        out.write(text)
        out.flush()

    except BrokenPipeError:
        # The reader stopped (`| head`): not an error of ours. Point stdout
        # at devnull so the interpreter's final flush cannot raise again.
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, out.fileno())
        os.close(devnull)

    return EXIT_OK


def can_encode(stream: object, text: str) -> bool:
    """Whether ``stream``'s encoding can write ``text``."""
    encoding = getattr(stream, "encoding", None) or "ascii"

    try:
        text.encode(encoding)
    except (UnicodeEncodeError, LookupError):
        return False

    return True


def output_width() -> int:
    """The terminal's width, or the default when stdout is not one."""
    if not sys.stdout.isatty():
        return DEFAULT_WIDTH

    return shutil.get_terminal_size((DEFAULT_WIDTH, 24)).columns


def use_color(no_color: bool) -> bool:
    """Colour only a terminal, and never with --no-color or NO_COLOR set.

    NO_COLOR counts when present and not empty (https://no-color.org).
    """
    return not no_color and not os.environ.get("NO_COLOR") and sys.stdout.isatty()
