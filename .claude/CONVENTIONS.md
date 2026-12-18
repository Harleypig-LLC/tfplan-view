# tfplan-view conventions

**Version:** v1.2.0

How work is done in this repository. It holds what is specific to
tfplan-view; anything it does not mention follows ordinary practice for a
Python project.

## Branches and worktrees

- **Never commit on `main`.** It takes pull requests only, squash-merged,
  with the `ci` check green; the ruleset in `.github/rulesets/main.json`
  enforces that, and the `no-commit-to-branch` hook refuses a local commit
  to it.
- **One branch per issue, named `feature/<n>-<slug>`**, where `<n>` is the
  issue number and `<slug>` a few words for the change:
  `feature/27-hygiene`.
- **An older release line is fixed on a branch named `release/<line>`**,
  such as `release/1.0`, cut from that line's latest release tag. Like
  `main`, it is never committed to directly: it takes pull requests only,
  squash-merged, with the `ci` check green. A fix for it is still worked
  on a `feature/<n>-<slug>` branch, whose pull request targets the release
  branch.
- **Work in a git worktree**, one per branch, in one central directory
  that holds the worktrees of every repository you work on, never inside
  or beside the main checkout, so the main checkout stays on `main`.

## Commits

- **Conventional Commits**: `type(scope): subject`, with a type such as
  `feat`, `fix`, `docs`, `test`, `chore`, `refactor` or `ci`. The scope is
  optional and names the part touched: `tree`, `table`, `tui`, `model`,
  `fixtures`.
- **Every commit names its issue with `Refs #N`** in the body, on a line of
  its own.

## Pull requests

- **Run `/code-review` on the diff before merging**, and fix each finding
  or say in the PR body why it stands.
- **Close only the issues the PR finishes.** Write `Closes #N` only where
  the PR completes the whole issue; for an issue it only advances, write
  `Refs #N`. GitHub reads `close`, `fix` and `resolve` in any form as a
  closing keyword, so never put one of them next to an issue number the PR
  must leave open.
- The PR body says what changed, how it was tested, and how to check it by
  hand.

## Python

- **Poetry** manages the environment and the lock file. Add a dependency
  with `poetry add`, keep `poetry.lock` committed and in step
  (`poetry check --lock`), and run tools with `poetry run`.
- **Pydantic v2** models the plan JSON. Use the v2 API (`model_validate`,
  `field_validator`, `ConfigDict`), never the v1 compatibility layer.
- The supported Pythons are 3.11 and the newest stable release; CI tests
  both.

## Checks

Every pull request passes these, in CI and before it is pushed. Run them
in an environment synced with the `tui` extra (`poetry sync --extras tui`),
as CI is: without Textual, pyright reports errors and the interactive-view
tests are skipped, so a local run would not match CI.

- `poetry run ruff check .` and `poetry run ruff format --check .`
- `poetry run pyright`
- `poetry run pytest`, which leaves the temp directory as it found it
- `pre-commit run --all-files`, which adds hadolint on the `Dockerfile`,
  markdownlint, the 78-column prose wrap, and actionlint and zizmor on the
  workflows

The fix-mode config, `.pre-commit-config-fix.yaml`, applies ruff's fixes
and whitespace fixes. Anyone, agent or person, may run it.

## Markdown

- **Wrap prose at 78 columns.** `.github/scripts/prose-wrap` checks it,
  counting characters, and exempts code fences, tables, reference-link
  definitions, headings and a line that is one unbreakable word.
- **Pass markdownlint**, as configured in `.markdownlint-cli2.yaml`.
