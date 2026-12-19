"""Command-line entry point: parse arguments, resolve and load the plans."""

from __future__ import annotations

import argparse
import codecs
import io
import os
import shutil
import sys
from collections.abc import Sequence

from tfplan_view import __version__
from tfplan_view.model import ConfigPlan, load_configs
from tfplan_view.render_table import UNICODE_TABLE_GLYPHS, render_table
from tfplan_view.render_tree import DEFAULT_WIDTH, UNICODE_GLYPHS, render_tree
from tfplan_view.sources import InputError, UsageError, resolve_sources
from tfplan_view.summary import masking_lines

EXIT_OK = 0
EXIT_INPUT = 1
EXIT_USAGE = 2

PROG = "tfplan-view"

SOURCE_HELP = """\
SOURCE is one of:
  NAME=PATH   plan JSON from `terraform show -json` (or `tofu show -json`)
  NAME=!      that config failed to plan (rendered as failed, never as no change)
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
        help="show the known planned values under each resource; "
        "--interactive always shows them",
    )

    parser.add_argument(
        "--outputs",
        action="store_true",
        help="show output changes in the tree; without it they are counted "
        "on the summary line only (outputs=N); the table always shows them, and "
        "--interactive starts with them shown only when it is given (its "
        "o key toggles them)",
    )

    parser.add_argument(
        "--interactive",
        action="store_true",
        help="open the tree in an interactive interface (needs the `tui` "
        "extra); not with --format table",
    )

    parser.add_argument(
        "--explain-masking",
        action="store_true",
        help="after the output, list everything masked, the rule that masked "
        "it, and where the matching secret was found (never the secret); "
        "not with --interactive",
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

    wrapping = parser.add_mutually_exclusive_group()

    wrapping.add_argument(
        "--no-wrap",
        action="store_true",
        help="never wrap, even on a terminal, so each table row is one line "
        "(output that is not a terminal never wraps)",
    )

    wrapping.add_argument(
        "--width",
        type=_positive_int,
        metavar="N",
        help="wrap to N columns, terminal or not",
    )

    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )

    parser.add_argument("sources", nargs="+", metavar="SOURCE", help="a plan to show")

    return parser


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        value = 0

    if value < 1:
        raise argparse.ArgumentTypeError(f"not a positive whole number: {text!r}")

    return value


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return its exit status."""
    parser = build_parser()

    # argparse itself exits 2 on a usage error, which is the contract's code.
    args = parser.parse_args(argv)

    # Refused before any plan is read, so a bad combination is a usage error
    # whatever the sources are.
    if args.interactive and args.format == "table":
        parser.print_usage(sys.stderr)
        print(
            f"{PROG}: error: --interactive shows the tree; "
            "it cannot be combined with --format table",
            file=sys.stderr,
        )
        return EXIT_USAGE

    if args.interactive and args.explain_masking:
        parser.print_usage(sys.stderr)
        print(
            f"{PROG}: error: --explain-masking follows the printed output; "
            "it cannot be combined with --interactive",
            file=sys.stderr,
        )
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
        configs = load_configs(sources)
    except InputError as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return EXIT_INPUT

    if args.interactive:
        return interactive(configs, args)

    out = sys.stdout
    glyphs = UNICODE_TABLE_GLYPHS if args.format == "table" else "".join(UNICODE_GLYPHS)
    unicode_ok = can_encode(out, glyphs)

    # Plan text the stream cannot encode is written as backslash escapes
    # rather than raising UnicodeEncodeError partway through the tree.
    if isinstance(out, io.TextIOWrapper):
        out.reconfigure(errors="backslashreplace")

    options = {
        "group": args.group,
        "detailed": args.detailed,
        "color": use_color(args.no_color),
        "ascii": args.ascii or not unicode_ok,
        "width": None if args.no_wrap else args.width or output_width(),
        "encoding": stream_encoding(out),
    }

    if args.format == "table":
        text = render_table(configs, **options)

    else:
        text = render_tree(configs, outputs=args.outputs, **options)

    if args.explain_masking:
        lines = masking_lines(configs, options["width"], options["encoding"])
        text += "\n" + "".join(line + "\n" for line in lines)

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


def interactive(configs: Sequence[ConfigPlan], args: argparse.Namespace) -> int:
    """Run the interactive interface, or exit 2 when its extra is missing."""
    from tfplan_view.tui import TextualMissing, run_interactive

    try:
        return run_interactive(configs, group=args.group, outputs=args.outputs)
    except TextualMissing as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return EXIT_USAGE


def stream_encoding(stream: object) -> str:
    """``stream``'s encoding by its codec name, ASCII when it has none."""
    try:
        return codecs.lookup(getattr(stream, "encoding", None) or "ascii").name
    except LookupError:
        return "ascii"


def can_encode(stream: object, text: str) -> bool:
    """Whether ``stream``'s encoding can write ``text``."""
    encoding = getattr(stream, "encoding", None) or "ascii"

    try:
        text.encode(encoding)
    except (UnicodeEncodeError, LookupError):
        return False

    return True


def output_width() -> int | None:
    """The terminal's width; None, no wrapping, when stdout is not one.

    Like ``ls``, output read by a program is not wrapped, so ``| grep``
    never misses a wrapped address.
    """
    if not sys.stdout.isatty():
        return None

    return shutil.get_terminal_size((DEFAULT_WIDTH, 24)).columns


def use_color(no_color: bool) -> bool:
    """Colour only a terminal, and never with --no-color or NO_COLOR set.

    NO_COLOR counts when present and not empty (https://no-color.org).
    """
    return not no_color and not os.environ.get("NO_COLOR") and sys.stdout.isatty()
