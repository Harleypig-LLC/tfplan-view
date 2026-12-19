import hashlib
import io
import subprocess
import sys
from pathlib import Path

import pytest

from tfplan_view import __version__
from tfplan_view.cli import (
    EXIT_INPUT,
    EXIT_OK,
    EXIT_USAGE,
    build_parser,
    main,
    output_width,
    use_color,
)


def run(capsys, *argv):
    """Run main() and return (status, stdout, stderr), whichever way it exits."""
    try:
        status = main(list(argv))
    except SystemExit as exc:
        status = exc.code

    out, err = capsys.readouterr()

    return status, out, err


# --- parsing ---------------------------------------------------------------


def test_defaults_are_tree_and_config():
    args = build_parser().parse_args(["a=b.json"])

    assert args.format == "tree"
    assert args.group == "config"
    assert not args.detailed
    assert not args.outputs
    assert not args.interactive
    assert not args.no_color
    assert args.sources == ["a=b.json"]


def test_every_option_parses():
    args = build_parser().parse_args(
        [
            "--format",
            "table",
            "--group",
            "action",
            "--detailed",
            "--outputs",
            "--interactive",
            "--no-color",
            "a=b.json",
            "c=!",
            "plans",
        ]
    )

    assert args.format == "table"
    assert args.group == "action"
    assert args.detailed and args.outputs and args.interactive and args.no_color
    assert args.sources == ["a=b.json", "c=!", "plans"]


def test_help_exits_zero_and_documents_the_contract(capsys):
    status, out, _ = run(capsys, "--help")

    assert status == 0
    assert "NAME=PATH" in out
    assert "NAME=!" in out
    assert "DIR/<name>.failed" in out
    assert "--format {tree,table}" in out
    assert "--group {config,action}" in out
    assert "terraform show -json tfplan > tfplan.json" in out


def test_version(capsys):
    status, out, _ = run(capsys, "--version")

    assert status == 0
    assert __version__ in out


# --- usage errors: exit 2 --------------------------------------------------


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--format", "json", "a=b.json"],
        ["--group", "type", "a=b.json"],
        ["--bogus", "a=b.json"],
    ],
    ids=["no-source", "bad-format", "bad-group", "unknown-option"],
)
def test_argparse_usage_errors_exit_2(capsys, argv):
    status, out, err = run(capsys, *argv)

    assert status == EXIT_USAGE
    assert out == ""
    assert "usage:" in err


@pytest.mark.parametrize(
    "source", ["=plan.json", "servers="], ids=["empty-name", "empty-path"]
)
def test_malformed_source_exits_2(capsys, source):
    status, out, err = run(capsys, source)

    assert status == EXIT_USAGE
    assert out == ""
    assert "usage:" in err


def test_duplicate_name_exits_2(capsys, tmp_path, write_plan):
    write_plan("servers.json")

    status, _, err = run(capsys, f"servers={tmp_path}/servers.json", str(tmp_path))

    assert status == EXIT_USAGE
    assert "'servers' given more than once" in err


# --- input errors: exit 1 --------------------------------------------------


def test_missing_plan_file_exits_1(capsys, tmp_path):
    status, out, err = run(capsys, f"servers={tmp_path}/nope.json")

    assert status == EXIT_INPUT
    assert out == ""
    assert "servers:" in err


def test_missing_directory_exits_1(capsys, tmp_path):
    status, _, err = run(capsys, str(tmp_path / "nope"))

    assert status == EXIT_INPUT
    assert "not a directory" in err


def test_invalid_json_exits_1_without_echoing_it(capsys, tmp_path):
    path = tmp_path / "servers.json"
    path.write_text('{"password": "s3cr3t-value", ', encoding="utf-8")

    status, out, err = run(capsys, f"servers={path}")

    assert status == EXIT_INPUT
    assert "not JSON" in err
    assert "s3cr3t-value" not in out + err


@pytest.mark.parametrize(
    "data",
    [[], "plan", {"values": {}}],
    ids=["list", "string", "state-not-plan"],
)
def test_json_that_is_not_a_plan_exits_1(capsys, write_plan, data):
    path = write_plan("servers.json", data)

    status, _, err = run(capsys, f"servers={path}")

    assert status == EXIT_INPUT
    assert "not plan JSON" in err


@pytest.mark.parametrize(
    "data",
    [
        {"format_version": "2.0", "resource_changes": []},
        {"format_version": "1.0", "values": {"root_module": {"x": "s3cr3t-value"}}},
        {"format_version": "1.2", "resource_changes": [{"x": "s3cr3t-value"}]},
    ],
    ids=["format-major-2", "state-with-format-version", "malformed-change"],
)
def test_plan_the_model_rejects_exits_1_without_echoing_it(capsys, write_plan, data):
    path = write_plan("servers.json", data)

    status, out, err = run(capsys, f"servers={path}")

    assert status == EXIT_INPUT
    assert out == ""
    assert err.startswith("tfplan-view: servers:")
    assert "s3cr3t-value" not in err


def test_a_saved_plan_file_exits_1_with_the_conversion(capsys, tmp_path):
    path = tmp_path / "servers.tfplan"
    path.write_bytes(b"PK\x03\x04SENSITIVE-CANARY-ZIP\xff\xfe")

    status, out, err = run(capsys, f"servers={path}")

    assert status == EXIT_INPUT
    assert out == ""
    assert "a saved plan file, not plan JSON" in err
    assert "terraform show -json" in err
    assert "SENSITIVE-CANARY" not in err


def test_one_bad_plan_among_good_ones_exits_1(capsys, tmp_path, write_plan):
    good = write_plan("good.json")
    bad = tmp_path / "bad.json"
    bad.write_text("nope", encoding="utf-8")

    status, _, err = run(capsys, f"good={good}", f"bad={bad}")

    assert status == EXIT_INPUT
    assert "bad:" in err


# --- rendering -------------------------------------------------------------

FIXTURE_PLANS = Path(__file__).parent / "fixtures" / "plans"


def test_valid_input_renders_the_tree_and_exits_0(capsys):
    status, out, err = run(capsys, str(FIXTURE_PLANS), "broken=!")

    assert status == EXIT_OK
    assert err == ""
    assert out.startswith("empty_unknown  +3 ~2\n")
    assert out.endswith("; 1 no change (no_changes)\n")
    assert "Summary: 1 failed (broken);" in out


def test_group_and_detailed_reach_the_renderer(capsys):
    _, out, _ = run(
        capsys, "--group", "action", "--detailed", f"m={FIXTURE_PLANS}/modules.json"
    )

    assert out.startswith("create  +5\n")
    assert "name = b.example" in out


# --- output changes in the tree (#36) ---------------------------------------


def test_help_documents_outputs(capsys):
    _, out, _ = run(capsys, "--help")
    text = " ".join(out.split())

    assert "--outputs show output changes in the tree" in text
    assert "counted on the summary line only (outputs=N)" in text


def test_the_tree_leaves_outputs_out_by_default(capsys):
    status, out, _ = run(capsys, f"s={FIXTURE_PLANS}/sensitive.json")

    assert status == EXIT_OK
    assert out.startswith("s  +1 ~3 -1\n")
    assert "output changes" not in out
    assert "secret_out" not in out
    assert "(+1 ~3 -1 outputs=1)" in out


def test_the_outputs_flag_puts_the_count_on_the_config_line(capsys):
    # Red if --outputs stops reaching the line counts.
    status, out, _ = run(capsys, "--outputs", f"s={FIXTURE_PLANS}/sensitive.json")

    assert status == EXIT_OK
    assert out.startswith("s  +1 ~3 -1 outputs=1\n")
    assert "(+1 ~3 -1 outputs=1)" in out


def test_outputs_reaches_the_tree(capsys):
    _, out, _ = run(capsys, "--outputs", f"s={FIXTURE_PLANS}/sensitive.json")

    assert "│\n└── output changes\n    └── secret_out  (update)\n" in out


def test_outputs_leaves_the_table_unchanged(capsys):
    # The table always lists output rows; the flag is the tree's alone.
    plan = f"s={FIXTURE_PLANS}/sensitive.json"
    _, without, _ = run(capsys, "--format", "table", plan)
    _, with_flag, _ = run(capsys, "--format", "table", "--outputs", plan)

    assert with_flag == without
    assert "output.secret_out" in without


def test_ascii_reaches_the_renderer(capsys):
    _, out, _ = run(capsys, "--ascii", f"m={FIXTURE_PLANS}/modules.json")

    assert "|-- hosts" in out


# --- the interactive interface (#8) ---------------------------------------


@pytest.mark.parametrize(
    ("flags", "outputs"), [((), False), (("--outputs",), True)], ids=["", "outputs"]
)
def test_interactive_opens_the_interface_with_the_plans(
    capsys, monkeypatch, flags, outputs
):
    calls = []

    def fake(configs, *, group, outputs):
        calls.append(([c.name for c in configs], group, outputs))
        return 0

    monkeypatch.setattr("tfplan_view.tui.run_interactive", fake)

    # --detailed stays accepted: the interface always shows the details.
    status, out, _ = run(
        capsys,
        "--interactive",
        "--group",
        "action",
        "--detailed",
        *flags,
        f"m={FIXTURE_PLANS}/modules.json",
    )

    assert status == EXIT_OK
    assert out == ""
    assert calls == [(["m"], "action", outputs)]


def test_interactive_returns_the_interfaces_status(capsys, monkeypatch):
    monkeypatch.setattr("tfplan_view.tui.run_interactive", lambda *a, **k: 3)

    status, _, _ = run(capsys, "--interactive", f"m={FIXTURE_PLANS}/modules.json")

    assert status == 3


def test_interactive_without_the_extra_exits_2_with_the_install_hint(
    capsys, monkeypatch
):
    from tfplan_view.tui import INSTALL_HINT, TextualMissing

    def missing(*args, **kwargs):
        raise TextualMissing

    monkeypatch.setattr("tfplan_view.tui.run_interactive", missing)

    status, out, err = run(capsys, "--interactive", f"m={FIXTURE_PLANS}/modules.json")

    assert status == EXIT_USAGE
    assert out == ""
    assert err.startswith("tfplan-view: ")
    assert INSTALL_HINT in err


def test_interactive_reads_the_plans_first_so_bad_input_exits_1(
    capsys, monkeypatch, tmp_path
):
    def never(*args, **kwargs):
        raise AssertionError("opened with unreadable input")

    monkeypatch.setattr("tfplan_view.tui.run_interactive", never)

    status, _, err = run(capsys, "--interactive", f"x={tmp_path}/missing.json")

    assert status == EXIT_INPUT
    assert "missing.json" in err


def test_interactive_with_format_table_is_a_usage_error(capsys, tmp_path):
    # Refused before any plan is read: the file does not exist.
    status, out, err = run(
        capsys, "--interactive", "--format", "table", f"x={tmp_path}/missing.json"
    )

    assert status == EXIT_USAGE
    assert out == ""
    assert "cannot be combined with --format table" in err
    assert "missing.json" not in err


def test_help_says_interactive_is_not_for_the_table(capsys):
    _, out, _ = run(capsys, "--help")

    assert "not with --format table" in " ".join(out.split())


def test_format_table_renders_the_table(capsys):
    status, out, _ = run(
        capsys,
        "--format",
        "table",
        "--group",
        "action",
        f"m={FIXTURE_PLANS}/modules.json",
    )

    assert status == EXIT_OK
    assert out.startswith("┌")
    assert "│ m      │ delete │ terraform_data │ terraform_data.worker[2]" in out
    assert out.endswith("Summary: 0 failed; 1 with changes (+5 ~1 -1); 0 no change\n")


def test_detailed_reaches_the_table(capsys):
    _, out, _ = run(
        capsys, "--format", "table", "--detailed", f"m={FIXTURE_PLANS}/modules.json"
    )

    assert '│   input.name = "b.example"' in out


# --- wrapping --------------------------------------------------------------

# A tree line with a tag that wraps, whole.
MOVED = "(move, from terraform_data.renamed_old)"
DISK0 = 'module.hosts["b.example"].module.disks.terraform_data.disk[0]'
TWO_PLANS = (f"e={FIXTURE_PLANS}/every_action.json", f"m={FIXTURE_PLANS}/modules.json")


@pytest.mark.parametrize("format_", ["tree", "table"])
def test_nothing_wraps_when_stdout_is_not_a_terminal(capsys, format_):
    _, out, _ = run(capsys, "--format", format_, *TWO_PLANS)
    lines = out.splitlines()

    assert any(line.startswith("Summary: ") and "0 no change" in line for line in lines)

    if format_ == "table":
        assert max(len(line) for line in lines) > 80
        assert any(DISK0 in line for line in lines)

    else:
        assert any(line.endswith(MOVED) for line in lines)


@pytest.mark.parametrize("format_", ["tree", "table"])
def test_width_wraps_every_line_including_the_summary(capsys, format_):
    width = 60 if format_ == "table" else 40
    _, out, _ = run(capsys, "--format", format_, "--width", str(width), *TWO_PLANS)
    lines = out.splitlines()

    assert not any(line.endswith(MOVED) for line in lines)
    assert lines[-1].strip() == "0 no change"

    # A tree's tag wraps but a piece of it stays whole, so only the table
    # holds every line to the width.
    if format_ == "table":
        assert max(len(line) for line in lines) <= width
        assert not any(DISK0 in line for line in lines)

    else:
        assert any(line.endswith("(move,") for line in lines)


@pytest.mark.parametrize("format_", ["tree", "table"])
def test_a_terminal_wraps_to_its_width(capsys, monkeypatch, format_):
    width = 60 if format_ == "table" else 40
    monkeypatch.setattr("tfplan_view.cli.output_width", lambda: width)

    _, out, _ = run(capsys, "--format", format_, *TWO_PLANS)
    lines = out.splitlines()

    assert lines[-1].strip() == "0 no change"

    if format_ == "table":
        assert max(len(line) for line in lines) <= width

    else:
        assert any(line.endswith("(move,") for line in lines)


@pytest.mark.parametrize("format_", ["tree", "table"])
def test_no_wrap_keeps_every_row_on_one_line_even_on_a_terminal(
    capsys, monkeypatch, format_
):
    monkeypatch.setattr("tfplan_view.cli.output_width", lambda: 40)

    _, out, _ = run(capsys, "--format", format_, "--no-wrap", *TWO_PLANS)

    lines = out.splitlines()

    if format_ == "table":
        assert max(len(line) for line in lines) > 80
        assert any(DISK0 in line for line in lines)

    else:
        assert any(line.endswith(MOVED) for line in lines)


@pytest.mark.parametrize(
    "argv",
    [["--width", "0"], ["--width", "wide"], ["--width", "60", "--no-wrap"]],
    ids=["zero", "not-a-number", "with-no-wrap"],
)
def test_a_bad_width_is_a_usage_error(capsys, argv):
    status, out, _ = run(capsys, *argv, f"m={FIXTURE_PLANS}/modules.json")

    assert status == EXIT_USAGE
    assert out == ""


def test_no_colour_when_stdout_is_not_a_terminal(capsys, monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)

    _, out, _ = run(capsys, f"m={FIXTURE_PLANS}/modules.json")

    assert "\x1b" not in out


@pytest.mark.parametrize(
    ("tty", "no_color_flag", "env", "expected"),
    [
        (True, False, None, True),
        (False, False, None, False),
        (True, True, None, False),
        (True, False, "1", False),
        (True, False, "", True),
    ],
    ids=["tty", "not-a-tty", "--no-color", "NO_COLOR", "empty-NO_COLOR"],
)
def test_use_color(monkeypatch, tty, no_color_flag, env, expected):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: tty, raising=False)

    if env is None:
        monkeypatch.delenv("NO_COLOR", raising=False)

    else:
        monkeypatch.setenv("NO_COLOR", env)

    assert use_color(no_color_flag) is expected


def test_a_terminal_gets_colour(capsys, monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setattr("tfplan_view.cli.use_color", lambda no_color: not no_color)

    _, out, _ = run(capsys, f"m={FIXTURE_PLANS}/modules.json")
    _, plain, _ = run(capsys, "--no-color", f"m={FIXTURE_PLANS}/modules.json")

    assert "\x1b[" in out
    assert "\x1b" not in plain


# --- the console entry point -----------------------------------------------


def test_python_dash_m_runs_the_cli():
    result = subprocess.run(
        [sys.executable, "-m", "tfplan_view", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0
    assert "usage: tfplan-view" in result.stdout


# --- streams that cannot encode the glyphs --------------------------------


def ascii_stdout(monkeypatch, encoding="ascii"):
    buffer = io.BytesIO()
    stream = io.TextIOWrapper(buffer, encoding=encoding)
    monkeypatch.setattr(sys, "stdout", stream)

    return stream, buffer


@pytest.mark.parametrize("encoding", ["ascii", "cp1252"])
def test_a_stream_that_cannot_encode_box_glyphs_gets_ascii(monkeypatch, encoding):
    stream, buffer = ascii_stdout(monkeypatch, encoding)

    status = main([f"m={FIXTURE_PLANS}/modules.json"])
    stream.flush()

    output = buffer.getvalue().decode(encoding)
    assert status == EXIT_OK
    assert "|-- hosts" in output
    assert "├" not in output


@pytest.mark.parametrize("encoding", ["ascii", "cp1252"])
def test_a_stream_that_cannot_encode_box_glyphs_gets_an_ascii_table(
    monkeypatch, encoding
):
    stream, buffer = ascii_stdout(monkeypatch, encoding)

    status = main(["--format", "table", f"m={FIXTURE_PLANS}/modules.json"])
    stream.flush()

    output = buffer.getvalue().decode(encoding)
    assert status == EXIT_OK
    assert output.startswith("+-")
    assert "| m " in output
    assert "│" not in output


def test_a_utf8_stream_keeps_the_box_table(monkeypatch):
    stream, buffer = ascii_stdout(monkeypatch, "utf-8")

    main(["--format", "table", f"m={FIXTURE_PLANS}/modules.json"])
    stream.flush()

    assert buffer.getvalue().decode("utf-8").startswith("┌─")


@pytest.mark.parametrize("encoding", ["ascii", "cp1252"])
def test_the_table_is_padded_after_unencodable_text_is_escaped(monkeypatch, encoding):
    stream, buffer = ascii_stdout(monkeypatch, encoding)

    status = main(["--format", "table", f"é日本={FIXTURE_PLANS}/modules.json"])
    stream.flush()

    output = buffer.getvalue().decode(encoding)
    table = output.split("\n\n")[0].splitlines()

    assert status == EXIT_OK
    assert "\\u65e5\\u672c" in output
    assert ("é" in output) == (encoding == "cp1252")
    # Every border line and row the same width: the padding counted the
    # escapes the stream needed.
    assert len({len(line) for line in table}) == 1


@pytest.mark.parametrize("encoding", ["ascii", "cp1252"])
def test_the_tree_wraps_after_unencodable_text_is_escaped(monkeypatch, encoding):
    stream, buffer = ascii_stdout(monkeypatch, encoding)

    status = main(["--width", "40", f"é日本={FIXTURE_PLANS}/sensitive.json"])
    stream.flush()

    output = buffer.getvalue().decode(encoding)
    assert status == EXIT_OK
    assert output.startswith("é\\u65e5" if encoding == "cp1252" else "\\xe9")

    for line in output.splitlines():
        if len(line) > 40:
            assert not any(sep in line.split("[", 1)[-1] for sep in ("; ", ", "))


def test_plan_text_the_stream_cannot_encode_is_escaped_not_raised(monkeypatch):
    stream, buffer = ascii_stdout(monkeypatch)

    status = main([f"héllo✓={FIXTURE_PLANS}/no_changes.json"])
    stream.flush()

    output = buffer.getvalue().decode("ascii")
    assert status == EXIT_OK
    assert "h\\xe9llo\\u2713  no change" in output


def test_a_utf8_stream_keeps_the_box_glyphs(monkeypatch):
    stream, buffer = ascii_stdout(monkeypatch, "utf-8")

    main([f"m={FIXTURE_PLANS}/modules.json"])
    stream.flush()

    assert "├── hosts" in buffer.getvalue().decode("utf-8")


# --- a closed pipe ---------------------------------------------------------


def test_a_reader_that_stops_early_gets_no_traceback(tmp_path):
    # More than a pipe buffer (64 KiB on Linux) of output, so the write
    # really meets the closed pipe.
    sources = [f"c{i}={FIXTURE_PLANS}/every_action.json" for i in range(200)]

    proc = subprocess.Popen(
        [sys.executable, "-m", "tfplan_view", "--detailed", *sources],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdout is not None and proc.stderr is not None

    proc.stdout.readline()
    proc.stdout.close()
    err = proc.stderr.read()
    proc.stderr.close()

    assert proc.wait(timeout=60) == EXIT_OK
    assert err == b""


# --- width -----------------------------------------------------------------


def test_no_width_when_stdout_is_not_a_terminal(monkeypatch):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False, raising=False)
    monkeypatch.setenv("COLUMNS", "200")

    assert output_width() is None


def test_width_follows_the_terminal(monkeypatch):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    monkeypatch.setenv("COLUMNS", "132")

    assert output_width() == 132


# --- --explain-masking (#29) -----------------------------------------------

FIXTURES = Path(__file__).parent / "fixtures"
CANARY = "SENSITIVE-CANARY"
SECRET = "SENSITIVE-CANARY-EXPLAIN-0001"

# Short and long canaries the substring rule must still catch: a password
# under 16 characters in a URL, a lower-case passphrase in a command, and a
# token embedded in an instance key.
PASSWORD = "Pa55w0rd!xyz"
PASSPHRASE = "correcthorsebatterystaple"
TOKEN = "tok3n-0123456789"


def _canary_plan() -> dict:
    return {
        "format_version": "1.2",
        "configuration": {"root_module": {}},
        "resource_changes": [
            {
                "address": f'x_thing.db["k-{TOKEN}"]',
                "mode": "managed",
                "type": "x_thing",
                "name": "db",
                "index": f"k-{TOKEN}",
                "change": {
                    "actions": ["create"],
                    "before": None,
                    "after": {
                        "secrets": {
                            "pw": PASSWORD,
                            "phrase": PASSPHRASE,
                            "token": TOKEN,
                        },
                        "dsn": f"postgres://app:{PASSWORD}@db/app",
                        "command": f"mysql --password={PASSPHRASE} -e 'select 1'",
                    },
                    "before_sensitive": False,
                    "after_sensitive": {"secrets": True},
                    "after_unknown": {},
                },
            }
        ],
    }


def _explained_plan() -> dict:
    """A plan whose secret is masked by every rule, as a value and as a key."""
    return {
        "format_version": "1.2",
        "configuration": {"root_module": {}},
        "resource_changes": [
            {
                "address": 'module.m["a.example"].x_thing.a',
                "module_address": 'module.m["a.example"]',
                "mode": "managed",
                "type": "x_thing",
                "name": "a",
                "change": {
                    "actions": ["create"],
                    "before": None,
                    "after": {
                        "pw": SECRET,
                        "label": "a.example",
                        "copy": SECRET,
                        "url": f"https://u:{SECRET}@h/",
                        "tags": {SECRET: "v"},
                    },
                    "before_sensitive": False,
                    "after_sensitive": {"pw": True, "label": True},
                    "after_unknown": {},
                },
            }
        ],
    }


def test_explain_masking_lists_each_mask_with_its_rule_and_source(capsys, write_plan):
    path = write_plan("servers.json", _explained_plan())

    status, out, _ = run(capsys, "--explain-masking", f"s={path}")

    assert status == EXIT_OK
    _, explained = out.split("\nMasked:\n")
    address = "module.m[<masked new data>#1].x_thing.a"
    source = f"collected from {address} after.pw"

    assert explained.splitlines() == [
        f"  s: {address} instance key [<masked new data>#1]: exact, "
        f"collected from {address} after.label",
        f"  s: {address} value copy: exact, {source}",
        f"  s: {address} value label: mark",
        f"  s: {address} value pw: mark",
        f"  s: {address} key tags[<masked new data>#1]: exact, {source}",
        f"  s: {address} value url: substring, {source}",
    ]


def test_explain_masking_never_shows_a_secret_its_length_or_hash(capsys, write_plan):
    path = write_plan("servers.json", _explained_plan())
    canaries = write_plan("canaries.json", _canary_plan())
    sensitive = FIXTURES / "plans" / "sensitive.json"
    secrets = (SECRET, PASSWORD, PASSPHRASE, TOKEN)

    # Positive control: the plan holds every one, in its unmarked copies too.
    plans = path.read_text() + canaries.read_text()
    assert all(plans.count(secret) >= 2 for secret in secrets)

    for fmt in ("tree", "table"):
        for detail in ((), ("--detailed",)):
            _, out, _ = run(
                capsys,
                "--format",
                fmt,
                *detail,
                "--explain-masking",
                f"s={path}",
                f"c={canaries}",
                f"t={sensitive}",
            )
            explained = out.split("Masked:")[1]

            # Positive control: the section is there and has something in it.
            assert "Masked:\n  s: " in out
            assert "  c: x_thing.db[<masked new data>#1] instance key" in explained
            assert CANARY not in out

            for secret in secrets:
                assert secret not in out
                assert f" {len(secret)}" not in explained
                assert hashlib.sha256(secret.encode()).hexdigest()[:6] not in out


def test_explain_masking_wraps_to_the_width_and_not_with_no_wrap(capsys, write_plan):
    path = write_plan("servers.json", _explained_plan())

    _, wrapped, _ = run(capsys, "--width", "50", "--explain-masking", f"s={path}")
    _, unwrapped, _ = run(capsys, "--no-wrap", "--explain-masking", f"s={path}")

    wrapped_lines = wrapped.split("Masked:\n")[1].splitlines()
    unwrapped_lines = unwrapped.split("Masked:\n")[1].splitlines()

    # The address alone is 33 columns, so every entry needs a second line.
    assert len(wrapped_lines) > len(unwrapped_lines) == 6
    assert all(len(line) <= 50 for line in wrapped_lines)
    assert all(line.startswith("  s: ") for line in unwrapped_lines)
    assert " ".join(w.strip() for w in wrapped_lines) == " ".join(
        u.strip() for u in unwrapped_lines
    )


def test_explain_masking_says_when_nothing_was_masked(capsys):
    status, out, _ = run(
        capsys, "--explain-masking", f"m={FIXTURES / 'plans' / 'modules.json'}"
    )

    assert status == EXIT_OK
    assert out.endswith("\n\nMasked:\n  nothing\n")


def test_explain_masking_is_left_out_without_the_option(capsys, write_plan):
    _, out, _ = run(capsys, f"s={write_plan('servers.json', _explained_plan())}")

    assert "Masked:" not in out


def test_explain_masking_with_interactive_is_a_usage_error(capsys, write_plan):
    path = write_plan("servers.json")

    status, _, err = run(capsys, "--interactive", "--explain-masking", f"s={path}")

    assert status == EXIT_USAGE
    assert "--explain-masking" in err


def test_a_masked_instance_key_renders_bare_in_the_tree_and_table(capsys, write_plan):
    path = write_plan("servers.json", _explained_plan())

    _, tree, _ = run(capsys, "--width", "200", f"s={path}")
    _, table, _ = run(capsys, "--format", "table", "--width", "200", f"s={path}")

    assert "<masked new data>#1  (create)" in tree
    assert '"<masked new data>' not in tree
    assert "module.m[<masked new data>#1].x_thing.a" in table
    assert '"<masked new data>' not in table
