# Development

Packaging and dependencies are managed with [Poetry][poetry] 2.x.

```sh
poetry sync --extras tui         # the package, the dev group and Textual
poetry run pytest                # tests
poetry run ruff check .          # lint
poetry run ruff format --check . # format
poetry run pyright               # type-check
pre-commit install               # run the hooks on every commit
pre-commit run --config .pre-commit-config-fix.yaml --all-files  # fix
```

The core has one runtime dependency, Pydantic 2.5 or later (the first
release with `JsonValue`); the `tui` extra adds Textual 8 or later.

The version lives only in `pyproject.toml`; change it with
`poetry version <rule>`, and the package reads it from its installed
metadata.

`poetry sync --extras tui` adds the interactive interface's dependency,
Textual; without it the tests that drive the interface are skipped, and
pyright cannot resolve the interface's imports. CI installs it.

The pre-commit hooks run pyright through `poetry run`, so the commit hook
and CI check types with the one version `poetry.lock` pins.

CI runs, for every pull request and every push to `main` or a
`release/**` branch, in one job whose check is named `ci`:
`poetry check --lock`, ruff, pyright, markdownlint with the 78-column
prose wrap, actionlint and zizmor on the workflows, and the tests on
Python 3.11 and 3.14, each under an empty `TMPDIR` that must still be
empty afterwards. [`CI.md`](CI.md) describes every workflow and job.

How work is done here (branches, commits, pull requests, the checks a
pull request passes) is in
[`.claude/CONVENTIONS.md`](../.claude/CONVENTIONS.md).

The test plans and how to regenerate them are in
[`tests/fixtures/README.md`](../tests/fixtures/README.md).

[poetry]: https://python-poetry.org/
