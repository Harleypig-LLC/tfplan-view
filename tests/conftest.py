import json
from pathlib import Path

import pytest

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
