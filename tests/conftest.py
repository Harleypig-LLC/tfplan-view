import json
import shutil
import tempfile
from pathlib import Path

import pytest

_OWN_BASETEMP = pytest.StashKey[Path]()


# Before the tmp_path plugin's own configure reads --basetemp, so a run
# leaves $TMPDIR as it found it: pytest's default keeps a pytest-of-<user>
# directory there. An explicit --basetemp is the caller's, and is kept.
@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    if config.option.basetemp is None:
        basetemp = Path(tempfile.mkdtemp(prefix="tfplan-view-tests-"))
        config.option.basetemp = basetemp
        config.stash[_OWN_BASETEMP] = basetemp


def pytest_unconfigure(config: pytest.Config) -> None:
    basetemp = config.stash.get(_OWN_BASETEMP, None)

    if basetemp is not None:
        shutil.rmtree(basetemp, ignore_errors=True)


# The smallest document load_plan accepts: real `terraform show -json` output
# carries much more, and the fixtures under tests/fixtures/ are that.
MINIMAL_PLAN = {"format_version": "1.2", "resource_changes": []}


@pytest.fixture
def write_plan(tmp_path: Path):
    def _write(name: str, data: object = MINIMAL_PLAN, directory: Path = tmp_path):
        path = directory / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    return _write
