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
            "--interactive",
            "--no-color",
            "a=b.json",
            "c=!",
            "plans",
        ]
    )

    assert args.format == "table"
    assert args.group == "action"
    assert args.detailed and args.interactive and args.no_color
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
    assert out.startswith("empty_unknown  +3 ~2 outputs=2\n")
    assert out.endswith("; 1 clean (no_changes)\n")
    assert "Summary: 1 failed (broken);" in out


def test_group_and_detailed_reach_the_renderer(capsys):
    _, out, _ = run(
        capsys, "--group", "action", "--detailed", f"m={FIXTURE_PLANS}/modules.json"
    )

    assert out.startswith("create  +5\n")
    assert 'input.name = "b.example"' in out


def test_ascii_reaches_the_renderer(capsys):
    _, out, _ = run(capsys, "--ascii", f"m={FIXTURE_PLANS}/modules.json")

    assert "|-- create" in out


def test_the_interactive_interface_exits_2_and_prints_nothing(capsys):
    status, out, err = run(capsys, "--interactive", f"m={FIXTURE_PLANS}/modules.json")

    assert status == EXIT_USAGE
    assert out == ""
    assert "not implemented yet (#8)" in err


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
    assert out.endswith("Summary: 0 failed; 1 with changes (+5 ~1 -1); 0 clean\n")


def test_detailed_reaches_the_table(capsys):
    _, out, _ = run(
        capsys, "--format", "table", "--detailed", f"m={FIXTURE_PLANS}/modules.json"
    )

    assert '│   input.name = "b.example"' in out


def test_the_table_wraps_to_80_off_a_terminal(capsys):
    _, out, _ = run(capsys, "--format", "table", f"m={FIXTURE_PLANS}/modules.json")

    assert max(len(line) for line in out.splitlines()[:-1]) <= 80
    assert not any(
        'module.hosts["b.example"].module.disks.terraform_data.disk[0]' in line
        for line in out.splitlines()
    )


@pytest.mark.parametrize("format_", ["tree", "table"])
def test_no_wrap_keeps_every_row_on_one_line(capsys, format_):
    _, out, _ = run(
        capsys,
        "--format",
        format_,
        "--no-wrap",
        f"e={FIXTURE_PLANS}/every_action.json",
        f"m={FIXTURE_PLANS}/modules.json",
    )

    lines = out.splitlines()
    assert max(len(line) for line in lines) > 80

    if format_ == "table":
        assert any(
            'module.hosts["b.example"].module.disks.terraform_data.disk[0]' in line
            for line in lines
        )

    else:
        assert any(line.endswith("content_sha512, id]") for line in lines)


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


# --- unbuilt outputs are refused before any plan is read -------------------


def test_the_interactive_interface_is_refused_before_reading_sources(capsys, tmp_path):
    status, out, err = run(
        capsys, "--interactive", f"x={tmp_path}/missing.json", "nodir"
    )

    assert status == EXIT_USAGE
    assert out == ""
    assert "not implemented yet (#8)" in err
    assert "missing.json" not in err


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
    assert "|-- create" in output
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


def test_plan_text_the_stream_cannot_encode_is_escaped_not_raised(monkeypatch):
    stream, buffer = ascii_stdout(monkeypatch)

    status = main([f"héllo✓={FIXTURE_PLANS}/no_changes.json"])
    stream.flush()

    output = buffer.getvalue().decode("ascii")
    assert status == EXIT_OK
    assert "h\\xe9llo\\u2713  clean" in output


def test_a_utf8_stream_keeps_the_box_glyphs(monkeypatch):
    stream, buffer = ascii_stdout(monkeypatch, "utf-8")

    main([f"m={FIXTURE_PLANS}/modules.json"])
    stream.flush()

    assert "├── create" in buffer.getvalue().decode("utf-8")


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


def test_width_is_the_default_when_stdout_is_not_a_terminal(monkeypatch):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False, raising=False)
    monkeypatch.setenv("COLUMNS", "200")

    assert output_width() == 80


def test_width_follows_the_terminal(monkeypatch):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    monkeypatch.setenv("COLUMNS", "132")

    assert output_width() == 132
