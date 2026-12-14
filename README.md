# tfplan-view

A compact, grouped view of one or more Terraform or OpenTofu plans.

`tfplan-view` reads the JSON that `terraform show -json` (or
`tofu show -json`) prints and draws every change across every config in
one place: as a tree, as a table, or in an interactive terminal
interface.

- **See a whole run at once.** Several configs' plans read as one view,
  grouped by config or by action, with one summary line.
- **A failure never reads as no change.** A config that failed to plan
  is shown as failed, and the summary always names the failed ones.
- **Secrets stay masked**, in every output, including copies of them the
  plan does not mark.
- **It only reads.** Your wrapper script makes the plan JSON and cleans
  it up; `tfplan-view` writes nothing.

## Install

The repository is private, so both routes need SSH access to it. Add the
`tui` extra for the interactive interface.

```sh
pipx install git+ssh://git@github.com/Harleypig-LLC/tfplan-view.git
pipx install 'tfplan-view[tui] @ git+ssh://git@github.com/Harleypig-LLC/tfplan-view.git'
```

`uv tool install` takes the same arguments. It needs Python 3.11 or later
and brings one dependency, Pydantic; a [container image](#container) is
published too.

## Use

Convert each saved plan to JSON, then name each config:

```sh
terraform -chdir=servers show -json tfplan > servers.json
tfplan-view servers=servers.json domains=domains.json broken=!
```

`NAME=!` says that config failed to plan. A directory works too: each
`<name>.json` in it is a plan and each `<name>.failed` a failure. The
output is a tree per config, its counts on the first line (this is the
`modules` plan from [`tests/fixtures/`](tests/fixtures/README.md)):

```text
servers  +5 ~1 -1
├── hosts
│   ├── a.example  (update)
│   └── b.example
│       ├── boot_disk  (create)
│       ├── disks  (create ×2)
│       ├── firewall  (create)
│       └── instance  (create)
└── terraform_data.worker  (delete)
broken  FAILED: did not plan
domains  no change

Summary: 1 failed (broken); 1 with changes (+5 ~1 -1); 1 no change (domains)
```

The flags you will reach for first:

| Flag | Does |
| --- | --- |
| `--format table` | one change per row, for reading or for `grep` |
| `--group action` | actions on top, each config under them |
| `--detailed` | the values under each change, old `→` new |
| `--outputs` | show output changes, which are otherwise only counted |
| `--interactive` | open the tree in a terminal interface ([keys](docs/interactive.md)) |
| `--explain-masking` | list everything masked, and why |

Every flag, source form and exit status is in
[`docs/usage.md`](docs/usage.md), and `tfplan-view --help` prints them in
short.

## What it shows

Each resource address reads as a path into one object: `module.` goes, a
`for_each` key is an object key and a `count` index a list element, and
the action sits on the node in parentheses. The tree lists configs with
changes first, in the order given, then the failed and no-change ones by
name; the table and the summary line take the configs in that order too.
The default view stops a level below each top-level module call and rolls
the rest up into counts, so a large plan still fits on a screen.

`--detailed` hangs the values under each change: a create shows what it
will make, an update or a replace only what changes, with the attributes
that force a replacement marked. Plans from Terraform and OpenTofu render
the same. Every rule, with examples from real plans, is in
[`docs/output.md`](docs/output.md).

## Plans contain secrets

Plan JSON holds sensitive values in plain text, including the ones
Terraform hides on screen, so keep plans private and delete them once
rendered. `tfplan-view` masks every value the plan marks sensitive, on
each side of a change, as `<masked old data>` or `<masked new data>`. It
also masks any copy of a secret it finds elsewhere in the run, in any
config, since providers copy sensitive inputs into attributes nothing
marks. An unchanged secret is left out, as any unchanged value is.

Masking has limits: a secret that was transformed before it was copied,
or that nothing in the plan marks, cannot be recognised.
`--explain-masking` shows what was masked and by which rule.
[`docs/secrets.md`](docs/secrets.md) has the rules and the full list of
what they cannot catch.

## Container

An image is published to `ghcr.io/harleypig-llc/tfplan-view` for each
release, with the `tui` extra, running as a non-root user. Mount the plans
read-only at `/plans`, its working directory:

```sh
docker run --rm --read-only -v "$PWD/plans:/plans:ro" \
  ghcr.io/harleypig-llc/tfplan-view /plans
```

Pin it by digest in CI or a wrapper script. While the repository is
private, so is the image. [`docs/container.md`](docs/container.md) covers
the tags, pinning, `--interactive` in a container and building it
yourself.

## Development

Poetry 2.x manages the environment: `poetry sync`, then
`poetry run pytest`. Ruff, pyright, markdownlint and a 78-column prose
wrap run in pre-commit and in CI. The commands, the checks a pull request
passes and the test plans are in
[`docs/development.md`](docs/development.md).

## License

MIT; see [`LICENSE`](LICENSE).
