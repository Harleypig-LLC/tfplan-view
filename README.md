# tfplan-view

A compact, grouped view of one or more Terraform or OpenTofu plans.

`tfplan-view` reads the JSON that `terraform show -json <planfile>` (or
`tofu show -json <planfile>`) prints and renders every change across every
config in one place, grouped by config or by action. It is layout-agnostic:
the caller, usually a repository's own wrapper script, creates the plan
JSON, passes it in and cleans it up afterwards. `tfplan-view` only reads.

It reads **only that JSON**. It does not read a saved plan file, the
binary (zip) file `terraform plan -out=tfplan` writes; convert one first
with `terraform show -json tfplan > tfplan.json`. Support for saved plan
files is tracked in #13.

**Status:** the tree output (`--format tree`, compact and `--detailed`,
both groupings) is in place. The table (`--format table`, #6) and the
interactive interface (`--interactive`, #8) are not built yet; asking for
either exits 2 saying so.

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

The core needs Python 3.11 or later and one runtime dependency, Pydantic
2.5 or later (the first release with `JsonValue`).

## Usage

```text
tfplan-view [--format tree|table] [--group config|action] [--detailed]
            [--interactive] [--no-color] [--ascii] SOURCE...
```

Defaults: `--format tree`, `--group config`. Output goes to stdout and is
coloured only on a terminal, never with `--no-color` or a non-empty
`NO_COLOR`. `--ascii` draws the tree with ASCII instead of box-drawing
characters, and so does a stdout whose encoding cannot write them; any
other character it cannot encode is written as a backslash escape. A
bracket list wraps to the terminal's width (80 columns when stdout is not
a terminal), its continuation lines indented under the bracket. Output cut
short by its reader (`| head`) ends quietly, exit 0.

| `SOURCE` | Meaning |
|----------|---------|
| `NAME=PATH` | plan JSON from `terraform show -json` (or `tofu show -json`) |
| `NAME=!` | that config failed to plan: rendered as failed, never as clean |
| `DIR` | each `DIR/<name>.json` is a plan; `DIR/<name>.failed` marks a failure |

Every plan must be the JSON `show -json` prints, never the saved plan file
itself; a saved plan file is refused with exit 1. Convert it first:

```sh
terraform show -json tfplan > tfplan.json   # or: tofu show -json tfplan
```

Reading saved plan files directly is tracked in #13.

An argument containing `=` is `NAME=PATH` or `NAME=!`; anything else is a
directory. Only the first `=` splits, so `NAME=a=b.json` reads the file
`a=b.json`, and a file literally named `!` is reachable as `NAME=./!`. A
config name may appear only once across all sources.

| Exit | Meaning |
|------|---------|
| 0 | rendered |
| 1 | unreadable or invalid input |
| 2 | usage error |

Exit 1 covers a missing or unreadable file, a saved plan file, a file that
is not JSON or not a plan, a `DIR` that is missing or holds no plans, and a
`DIR` holding both `<name>.json` and `<name>.failed`. Exit 2 covers a
malformed `SOURCE`, an unknown option or value, a config name given
twice, and an output that is not built yet (`--format table`,
`--interactive`).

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

## What it shows

Three plans from the test fixtures and a config that failed to plan
(`tfplan-view m=modules.json s=sensitive.json quiet=no_changes.json
broken=!`):

```text
m  +5 ~1 -1
├── create
│   └── hosts
│       └── b.example  [boot_disk, firewall, instance]
│           └── disks  [disk[0], disk[1]]
├── update
│   └── hosts
│       └── a.example  [instance: input, output]
└── delete  [worker[2]]
s  +1 ~3 -1 outputs=1
├── create  [created]
├── update  [in_list: input, output; in_map: input, output; top: input, output;
│            output.secret_out]
└── delete  [destroyed]
quiet  clean
broken  FAILED: did not plan

Summary: 1 failed (broken); 2 with changes (+6 ~4 -2 outputs=1); 1 clean (quiet)
```

Each config line carries its counts: `+` create, `~` update, `-/+`
replace, `-` delete, then `move=`, `import=`, `forget=`, `other=` and
`outputs=`, leaving out zeros. Under it come its actions, then its module
path: a module call's name, and a `for_each` or `count` key as a level of
its own. A level's resources are in brackets by name and index, qualified
by type only where two would share a name; an output is `output.<name>`.
An update or replace names the attributes it changes, never their values.
Flags follow the name in parentheses: `-/+` or `+/-` on every replace,
`forgets old`, `importing`, `from <old address>` for a move, `deposed
<id>`, and an `other` change's own actions. Entries are separated by `;`
when any of them carries flags or attributes, else by `,`.

The summary line always names the failed configs, even as `0 failed`, so a
failure never reads as "no changes".

`--group action` puts the actions on top with each config under them,
carrying that action's count. Failed and clean configs then appear only in
the summary line.

`--detailed` puts each resource on its own line, with its known planned
values under it as `path = value`:

```text
update  ~1
└── m  ~1
    └── hosts
        └── a.example
            └── instance: input, output
                ├── id = "00000000-0000-4000-8000-000000000005"
                ├── input.name = "a.example"
                ├── input.tags[0] = "web"
                └── input.tags[1] = "db"
```

It leaves out `null`, `""`, `[]`, `{}` and anything unknown until apply,
at any depth. A masked value is shown bare, as `(sensitive)`, and a
masked map key as `[(sensitive)#1]`; every string from the plan is quoted,
so a plan that holds the text `(sensitive)` shows `"(sensitive)"`.
Control, format and surrogate characters in any plan text are escaped
(`\n`, `\x9b`, `\u202e`, `\U000e0041`), and a backslash is doubled, so
a value or key cannot add a line or send the terminal an escape sequence.

### Terraform and OpenTofu

OpenTofu plans (`tofu show -json`) render byte-for-byte the same as the
Terraform plans of the same configs, in every view; the tests check this
for every fixture. The fields that differ between the tools are ones the
output never shows: versions, the provider registry host, and Terraform's
`terraform_data.store` attribute, which is `null` there and so left out of
`--detailed` like any other `null`.

### Actions

Each config is shown as one of three states: **failed** (given as `NAME=!`
or `DIR/<name>.failed`, or a plan whose `errored` is true), **clean** (it
planned and nothing changes), or its changes. A failure never reads as
clean.

| Action | From the plan's `actions` |
|--------|---------------------------|
| `create` | `["create"]` |
| `update` | `["update"]` |
| `delete` | `["delete"]` |
| `replace` | `["delete", "create"]` (`-/+`) or `["create", "delete"]` (`+/-`); which order is kept |
| `replace`, flagged as forgetting | `["forget", "create"]` or `["create", "forget"]`: the old object leaves state rather than being destroyed |
| `move` | `["no-op"]` with a `previous_address` from a `moved` block |
| `forget` | `["forget"]`: removed from state by a `removed` block, not destroyed |
| `import` | `["no-op"]` that is importing; an import that also updates or replaces keeps that action and is flagged as importing |

Any other `no-op`, and every `read`, is not shown. An action list outside
this table is shown as `other`, carrying the plan's own action names; a
valid plan is never refused for its actions. A change to a deposed object
names the object. Output changes are mapped the same way.

Only `format_version` 1.x is read, and the input must be a plan (it has
`resource_changes` or `planned_values`), not state.

## Plans contain secrets

Plan JSON carries sensitive values in plain text, including those Terraform
masks on screen. Write plans somewhere only you can read, never commit them,
and delete them once rendered. `tfplan-view` never writes plan data to disk.

### What is masked

Every output is built from one change model, and secrets are masked while
that model is built, so no output mode sees an unmasked value. A masked
value is shown as the fixed string `(sensitive)`, never as its length or a
hash; a masked map key is `(sensitive)#1`, `(sensitive)#2`, and so on.

**No prior value is kept.** The model holds the names of the attributes that
change and the planned (`after`) value, never the `before` value, and an
output only its planned value. A secret that exists only in the prior
state, such as a deleted resource's, a rotated password's old value, or an
attribute whose mark the prior state lost, has nowhere to appear.

The planned value is masked by two rules, and either alone leaks on real
plans:

- **By mark.** Anything `after_sensitive` marks, at any depth; a list whose
  marks are a different length from it; a value whose marks have a
  different shape and mark anything; and the whole value of an output that
  is marked or declared `sensitive`. Where a value is masked, what the plan
  says is unknown under it is reduced to one true or false.
- **By value.** Every value found under a mark (prior marks included), and
  every value and default of a variable declared `sensitive`, is
  remembered. Any string, map key, address or attribute name that equals a
  remembered string is masked, and so is any string containing one 6
  characters or longer. A number is compared by value, so `8080`, `8080.0`
  and `"8080"` all match a sensitive `8080`. This catches the copies
  providers make into attributes nothing marks, such as a computed `output`
  derived from a sensitive `input`.

What it cannot catch:

- a sensitive boolean, or a sensitive number of fewer than 3 digits, copied
  somewhere unmarked: neither is remembered, since every plan is full of
  them. Where they are marked they are masked;
- a secret transformed before it is copied (upper-cased, base64-encoded,
  hashed, split), or a secret under 6 characters embedded in a longer
  string;
- a map key, unless the whole map is marked: a mark on a value does not
  mark its key;
- a value passed to a child module's variable declared `sensitive`: the
  plan does not record module variable values, so only the marks the
  module propagates, and the variable's default, protect it;
- a secret that the provider and the plan never mark and no sensitive
  variable carries.

## Container

An image is published to `ghcr.io/harleypig-llc/tfplan-view` for every
release, tagged with the version. `latest` is the highest stable release:
a pre-release such as `1.2.0-rc1`, or a fix to an older line released
after a newer one, gets its version tag alone. It carries the `tui` extra,
runs as a non-root user, and holds no plan data. Mount the plans
directory at `/plans`, read-only, because plans hold secrets:

```sh
docker run --rm --read-only -v "$PWD/plans:/plans:ro" \
  ghcr.io/harleypig-llc/tfplan-view /plans
```

`--read-only` is optional; `tfplan-view` writes nothing, so it costs
nothing. The working directory is `/plans`, so `NAME=PATH` sources can be
relative to it:

```sh
docker run --rm --read-only -v "$PWD/plans:/plans:ro" \
  ghcr.io/harleypig-llc/tfplan-view account=account.json domains=!
```

`--interactive` needs a terminal, so add `-it` (the interface itself is
not built yet; #8 tracks it):

```sh
docker run --rm -it --read-only -v "$PWD/plans:/plans:ro" \
  ghcr.io/harleypig-llc/tfplan-view --interactive /plans
```

**Pin by digest** where the result matters, such as a CI job or a wrapper
script, so a re-pushed tag cannot change what runs. Each release's
workflow summary prints its digest, or read it from the registry, then
use it in place of the tag:

```sh
docker buildx imagetools inspect ghcr.io/harleypig-llc/tfplan-view:0.1.0
docker run --rm --read-only -v "$PWD/plans:/plans:ro" \
  ghcr.io/harleypig-llc/tfplan-view@sha256:<digest> /plans
```

While the repository is private, so is the image: `docker login ghcr.io`
with a token that has `read:packages` first.

To build it locally, `docker build -t tfplan-view .`; add
`--build-arg EXTRAS=` for an image without the `tui` extra.

## Development

Packaging and dependencies are managed with [Poetry][poetry] 2.x.

```sh
poetry sync                      # install the package and the dev group
poetry run pytest                # tests
poetry run ruff check .          # lint
poetry run ruff format --check . # format
pre-commit install               # run the hooks on every commit
pre-commit run --config .pre-commit-config-fix.yaml --all-files  # fix
```

The version lives only in `pyproject.toml`; change it with
`poetry version <rule>`, and the package reads it from its installed
metadata.

[poetry]: https://python-poetry.org/

CI runs the tests and ruff on Python 3.11 and 3.14 for every pull request
and every push to `main`, in one job whose check is named `ci`.

## License

MIT; see [`LICENSE`](LICENSE).
