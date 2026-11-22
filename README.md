# tfplan-view

A compact, grouped view of one or more Terraform or OpenTofu plans.

`tfplan-view` reads the JSON that `terraform show -json <planfile>` (or
`tofu show -json <planfile>`) prints and renders every change across every
config in one place, grouped by config or by action. It is layout-agnostic:
the caller, usually a repository's own wrapper script, creates the plan
JSON, passes it in and cleans it up afterwards. `tfplan-view` only reads.

**Status:** the package, the command line and input validation are in
place. Rendering is not implemented yet, so a valid invocation reads and
checks every plan, then exits 1 saying so.

## Install

The repository is private, so both routes need SSH access to it.

```sh
pipx install git+ssh://git@github.com/Harleypig-LLC/tfplan-view.git
uv tool install git+ssh://git@github.com/Harleypig-LLC/tfplan-view.git
```

The interactive interface needs the `tui` extra:

```sh
pipx install 'tfplan-view[tui] @ git+ssh://git@github.com/Harleypig-LLC/tfplan-view.git'
uv tool install 'tfplan-view[tui] @ git+ssh://git@github.com/Harleypig-LLC/tfplan-view.git'
```

The core has no runtime dependencies and needs Python 3.11 or later.

## Usage

```text
tfplan-view [--format tree|table] [--group config|action] [--detailed]
            [--interactive] [--no-color] SOURCE...
```

| `SOURCE` | Meaning |
|----------|---------|
| `NAME=PATH` | plan JSON from `terraform show -json` (or `tofu show -json`) |
| `NAME=!` | that config failed to plan: rendered as failed, never as clean |
| `DIR` | each `DIR/<name>.json` is a plan; `DIR/<name>.failed` marks a failure |

An argument containing `=` is `NAME=PATH` or `NAME=!`; anything else is a
directory. Only the first `=` splits, so `NAME=a=b.json` reads the file
`a=b.json`, and a file literally named `!` is reachable as `NAME=./!`. A
config name may appear only once across all sources.

Defaults: `--format tree`, `--group config`.

| Exit | Meaning |
|------|---------|
| 0 | rendered |
| 1 | unreadable or invalid input |
| 2 | usage error |

Exit 1 covers a missing or unreadable file, a file that is not JSON or not a
plan, a `DIR` that is missing or holds no plans, and a `DIR` holding both
`<name>.json` and `<name>.failed`. Exit 2 covers a malformed `SOURCE`, an
unknown option or value, and a config name given twice.

A wrapper typically writes one plan per config into a temporary directory
and hands that over:

```sh
tmp=$(mktemp -d) && trap 'rm -rf "$tmp"' EXIT
for cfg in account domains servers; do
  if terraform -chdir="$cfg" plan -out="$tmp/$cfg.tfplan" >/dev/null; then
    terraform -chdir="$cfg" show -json "$tmp/$cfg.tfplan" > "$tmp/$cfg.json"
  else
    touch "$tmp/$cfg.failed"
  fi
  rm -f "$tmp/$cfg.tfplan"
done
tfplan-view "$tmp"
```

## Plans contain secrets

Plan JSON carries sensitive values in plain text, including those Terraform
masks on screen. Write plans somewhere only you can read, never commit them,
and delete them once rendered. `tfplan-view` never writes plan data to disk.

## Development

```sh
uv sync                      # create .venv with the dev tools
uv run pytest                # tests
uv run ruff check .          # lint
uv run ruff format --check . # format
pre-commit install           # run the hooks on every commit
pre-commit run --config .pre-commit-config-fix.yaml --all-files  # fix
```

CI runs the tests and ruff on Python 3.11 and 3.14 for every pull request
and every push to `main`, in one job whose check is named `ci`.

## License

MIT; see [`LICENSE`](LICENSE).
