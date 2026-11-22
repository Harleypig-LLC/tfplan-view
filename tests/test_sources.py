import zipfile
from pathlib import Path

import pytest

from tfplan_view.sources import (
    InputError,
    Source,
    UsageError,
    load_plan,
    parse_source,
    resolve_sources,
)

from .conftest import MINIMAL_PLAN

# --- NAME=PATH and NAME=! --------------------------------------------------


def test_name_equals_path():
    assert parse_source("servers=out/servers.json") == [
        Source("servers", Path("out/servers.json"))
    ]


def test_name_equals_bang_is_a_failure():
    [source] = parse_source("servers=!")

    assert source.name == "servers"
    assert source.failed


def test_only_the_first_equals_splits():
    assert parse_source("servers=a=b.json") == [Source("servers", Path("a=b.json"))]


def test_a_path_named_bang_is_reachable_as_dot_slash():
    assert parse_source("servers=./!") == [Source("servers", Path("./!"))]


@pytest.mark.parametrize("arg", ["=x.json", "x=", "="])
def test_malformed_name_or_path_is_a_usage_error(arg):
    with pytest.raises(UsageError):
        parse_source(arg)


# --- DIR -------------------------------------------------------------------


def test_directory_of_plans_and_failures(tmp_path, write_plan):
    write_plan("servers.json")
    write_plan("harleydev.com.json")
    (tmp_path / "domains.failed").touch()
    (tmp_path / "README.md").touch()
    (tmp_path / "nested.json").mkdir()

    sources = parse_source(str(tmp_path))

    assert [(s.name, s.failed) for s in sources] == [
        ("domains", True),
        ("harleydev.com", False),
        ("servers", False),
    ]
    assert sources[2].path == tmp_path / "servers.json"


def test_directory_with_no_plans_is_an_input_error(tmp_path):
    (tmp_path / "README.md").touch()

    with pytest.raises(InputError, match=r"no <name>\.json"):
        parse_source(str(tmp_path))


def test_directory_with_plan_and_failure_for_one_name(tmp_path, write_plan):
    write_plan("servers.json")
    (tmp_path / "servers.failed").touch()

    with pytest.raises(InputError, match="both a plan and a failure marker"):
        parse_source(str(tmp_path))


def test_file_given_as_directory_is_an_input_error(write_plan):
    path = write_plan("servers.json")

    with pytest.raises(InputError, match="not a directory"):
        parse_source(str(path))


# --- resolve_sources -------------------------------------------------------


def test_sources_keep_argument_order(tmp_path, write_plan):
    write_plan("b.json")

    names = [s.name for s in resolve_sources(["z=!", str(tmp_path), "a=x.json"])]

    assert names == ["z", "b", "a"]


def test_duplicate_names_are_a_usage_error():
    with pytest.raises(UsageError, match="more than once"):
        resolve_sources(["servers=a.json", "servers=!"])


# --- load_plan -------------------------------------------------------------


def test_load_plan_reads_the_json(write_plan):
    path = write_plan("servers.json")

    plan = load_plan(Source("servers", path))

    assert plan.data == MINIMAL_PLAN
    assert not plan.failed


def test_load_plan_of_a_failure_reads_nothing():
    plan = load_plan(Source("servers", None))

    assert plan.failed
    assert plan.data is None


def test_load_plan_rejects_non_utf8(tmp_path):
    path = tmp_path / "servers.json"
    path.write_bytes(b"\xff\xfe\x00")

    with pytest.raises(InputError, match="not UTF-8"):
        load_plan(Source("servers", path))


def test_load_plan_names_a_saved_plan_file(tmp_path):
    # A real saved plan is a zip; this is one holding a canary.
    path = tmp_path / "servers.tfplan"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("tfplan", "SENSITIVE-CANARY-ZIP")

    with pytest.raises(InputError, match="a saved plan file") as info:
        load_plan(Source("servers", path))

    assert "terraform show -json" in str(info.value)
    assert "SENSITIVE-CANARY" not in str(info.value)


@pytest.mark.parametrize(
    "content",
    [b'{"password": "SENSITIVE-CANARY-J", ', b"\xff SENSITIVE-CANARY-U"],
    ids=["not-json", "not-utf8"],
)
def test_load_plan_chains_no_exception_holding_the_file(tmp_path, content):
    # JSONDecodeError.doc and UnicodeDecodeError.object hold the whole file.
    path = tmp_path / "servers.json"
    path.write_bytes(content)

    with pytest.raises(InputError) as info:
        load_plan(Source("servers", path))

    assert info.value.__cause__ is None
    assert info.value.__suppress_context__
    assert "SENSITIVE-CANARY" not in str(info.value)
