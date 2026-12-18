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
A newer push to a pull request cancels the CI and image runs it
supersedes; runs on `main`, `release/**` and tags are never cancelled.

Two tests keep CI's own files in step: each linter image pinned both in a
workflow and in `.pre-commit-config.yaml` must carry the same tag and
digest in both, and `CI.md` must carry each workflow file's current
digest, so a workflow edit fails the tests until the page is regenerated.

CI and the Dockerfile install Poetry from
`.github/requirements/poetry.txt`, pinned with hashes and compiled from
`poetry.in` beside it; `poetry.in` says how to change Poetry's version.

How work is done here (branches, commits, pull requests, the checks a
pull request passes) is in
[`.claude/CONVENTIONS.md`](../.claude/CONVENTIONS.md).

The test plans and how to regenerate them are in
[`tests/fixtures/README.md`](../tests/fixtures/README.md).

[poetry]: https://python-poetry.org/
