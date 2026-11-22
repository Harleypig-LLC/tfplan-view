import subprocess
import sys
import tomllib
from pathlib import Path

PYPROJECT = Path(__file__).resolve().parent.parent / "pyproject.toml"

# The console script the install put beside this interpreter, so the test
# runs the entry point a user runs rather than `python -m`.
SCRIPT = Path(sys.executable).parent / "tfplan-view"


def test_version_flag_reports_the_pyproject_version():
    # Read from the file, not the installed metadata, so a stale install or a
    # hard-coded __version__ cannot agree with itself.
    expected = tomllib.loads(PYPROJECT.read_text())["project"]["version"]

    result = subprocess.run(
        [SCRIPT, "--version"],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["tfplan-view", expected]
