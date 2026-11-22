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

**Status:** the tree (`--format tree`), the table (`--format table`) and
the interactive interface (`--interactive`) are in place, compact and
`--detailed`, in both groupings.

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
            [--outputs] [--interactive] [--explain-masking] [--no-color]
            [--ascii] [--no-wrap | --width N] SOURCE...
```

Defaults: `--format tree`, `--group config`. Output goes to stdout and is
coloured only on a terminal, never with `--no-color` or a non-empty
`NO_COLOR`. `--ascii` draws the tree or the table with ASCII instead of
box-drawing characters, and the tree's `→` and `×` as `->` and `x`; so does a
stdout whose encoding cannot write the box-drawing characters. Any other
character it cannot encode is written as a backslash escape, before the output
is laid out, so the borders and wrapping count the escape. On a terminal,
output wraps to its width, counted in the columns each character takes (two
for CJK and most emoji): a tree node's parenthesised part breaks at its commas
and continues under its opening parenthesis, a table's cells continue on the
lines below their row, and the summary line breaks after a `;`. A tree's names
and values never wrap. Output that is not a terminal is never wrapped, like
`ls`, so a `grep` never misses a wrapped address. `--no-wrap` turns wrapping
off on a terminal too, and `--width N` wraps to `N` columns whether or not
stdout is a terminal. Output cut short by its reader (`| head`) ends quietly,
exit 0.

`--outputs` shows output changes in the tree, under an `outputs` node.
Without it the tree leaves them out, and counts them: the config line and
the summary line carry `outputs=N` either way, so a config whose only
change is an output reads `outputs=1`, never `no change`. The table
always shows outputs and ignores the flag; `--interactive` starts with
them shown, and its `o` key shows or hides them.

`--interactive` opens the tree in a terminal interface, folded to one line
per config, with keys to switch the grouping and show the outputs; see
[`docs/interactive.md`](docs/interactive.md). It shows what the printed
tree shows with `--detailed`, whether or not `--detailed` is given.
It shows the tree only, so `--interactive --format table` is a usage
error. Without the `tui` extra it exits 2 and names the command that
installs it. The plans are read first, so unreadable input still exits 1.

`--explain-masking` adds a section after the output listing everything
that was masked, the rule that masked it, and where the matching secret
was found; see [What is masked](#what-is-masked). It follows the printed
output, so `--interactive --explain-masking` is a usage error.

| `SOURCE` | Meaning |
| --- | --- |
| `NAME=PATH` | plan JSON from `terraform show -json` (or `tofu show -json`) |
| `NAME=!` | that config failed to plan: rendered as failed, never as `no change` |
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
| --- | --- |
| 0 | rendered |
| 1 | unreadable or invalid input |
| 2 | usage error |

Exit 1 covers a missing or unreadable file, a saved plan file, a file that
is not JSON or not a plan, a `DIR` that is missing or holds no plans, and a
`DIR` holding both `<name>.json` and `<name>.failed`. Exit 2 covers a
malformed `SOURCE`, an unknown option or value, a config name given
twice, `--interactive` with `--format table` or `--explain-masking`, and
`--interactive` without the `tui` extra.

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

### The table

`--format table` puts one change on each row, under the columns
`CONFIG`, `ACTION`, `TYPE`, `ADDRESS` and `DETAIL`, followed by the
same summary line as the tree. Three plans from the test fixtures and a
config that failed to plan, at 80 columns (`tfplan-view --format table
--width 80 f=forget_import.json s=sensitive.json quiet=no_changes.json
broken=!`):

```text
┌────────┬───────────┬────────────────┬────────────────────┬───────────────────┐
│ CONFIG │ ACTION    │ TYPE           │ ADDRESS            │ DETAIL            │
├────────┼───────────┼────────────────┼────────────────────┼───────────────────┤
│ f      │ replace   │ random_id      │ random_id.         │ (-/+, importing)  │
│        │           │                │ imported_replaced  │ b64_std, b64_url, │
│        │           │                │                    │ dec, hex, id,     │
│        │           │                │                    │ keepers           │
│ f      │ import    │ random_id      │ random_id.imported │                   │
│ f      │ forget    │ terraform_data │ terraform_data.    │                   │
│        │           │                │ forgotten          │                   │
│ s      │ create    │ terraform_data │ terraform_data.    │                   │
│        │           │                │ created            │                   │
│ s      │ update    │ terraform_data │ terraform_data.    │ input, output     │
│        │           │                │ in_list            │                   │
│ s      │ update    │ terraform_data │ terraform_data.    │ input, output     │
│        │           │                │ in_map             │                   │
│ s      │ update    │ terraform_data │ terraform_data.top │ input, output     │
│ s      │ update    │                │ output.secret_out  │                   │
│ s      │ delete    │ terraform_data │ terraform_data.    │                   │
│        │           │                │ destroyed          │                   │
│ quiet  │ no change │                │                    │                   │
│ broken │ FAILED    │                │                    │                   │
└────────┴───────────┴────────────────┴────────────────────┴───────────────────┘

Summary: 1 failed (broken);
         2 with changes (+1 ~3 -/+1 -1 import=1 forget=1 outputs=1);
         1 no change (quiet)
```

`ADDRESS` is the full address, as `terraform state show` takes it; an
output is `output.<name>`, with no type. `DETAIL` holds what the tree puts
after a name: the flags in parentheses, then the attributes an update or
replace changes, never their values. Rows run in the order of the
grouping, config then action with `--group config` and action then config
with `--group action`, and within that by address, module path first and
an index by number. Configs keep the order they were given in, and actions
the tree's order. A failed or no-change config is a row of its own under
`--group config`, and only in the summary line under `--group action`.

When the table is wider than the width it wraps to, `DETAIL` narrows
first, as far as it can without cutting a word, so the address stays on
one line. If
that is not enough, the widest column narrows a column at a time: a cell
breaks after a space, or after a dot between an address's parts but never
inside an index, and a word is cut only when nothing else fits.

Piped into `grep`, `awk` or `cut`, nothing wraps, so each change is one
line:

```sh
tfplan-view --format table m=modules.json | grep disks
```

```text
│ m      │ create │ terraform_data │ module.hosts["b.example"].module.disks.terraform_data.disk[0] │               │
│ m      │ create │ terraform_data │ module.hosts["b.example"].module.disks.terraform_data.disk[1] │               │
```

`--detailed` puts each change's known values under its row, one
`path = value` to a line across the table's full width, with a rule
between changes. Values are left out and masked exactly as in the tree
(*What it shows*, below). The first lines of
`tfplan-view --format table --width 80 --detailed s=sensitive.json`:

```text
┌────────┬────────┬────────────────┬──────────────────────────┬───────────────┐
│ CONFIG │ ACTION │ TYPE           │ ADDRESS                  │ DETAIL        │
├────────┼────────┼────────────────┼──────────────────────────┼───────────────┤
│ s      │ create │ terraform_data │ terraform_data.created   │               │
│   input.nested.deeper[0] = <masked new data>                                │
├────────┬────────┬────────────────┬──────────────────────────┬───────────────┤
│ s      │ update │ terraform_data │ terraform_data.in_list   │ input, output │
│   id = "00000000-0000-4000-8000-000000000001"                               │
│   input[0].name = "first"                                                   │
│   input[0].token = <masked new data>                                        │
```

Values span the full width because they are the longest text in a plan
(hashes, ids), and a column of their own would wrap every one of them.
When wrapping, a value longer than the line is cut and continues
indented.

## What it shows

The tree reads each resource address as a path into one object. Three
plans from the test fixtures and a config that failed to plan
(`tfplan-view --width 80 m=modules.json s=sensitive.json
quiet=no_changes.json broken=!`):

```text
m  +5 ~1 -1
├── hosts
│   ├── a.example  (update)
│   └── b.example
│       ├── boot_disk  (create)
│       ├── disks  (create ×2)
│       ├── firewall  (create)
│       └── instance  (create)
└── terraform_data.worker  (delete)
s  +1 ~3 -1 outputs=1
├── terraform_data.created  (create)
├── terraform_data.destroyed  (delete)
├── terraform_data.in_list  (update)
├── terraform_data.in_map  (update)
└── terraform_data.top  (update)
broken  FAILED: did not plan
quiet  no change

Summary: 1 failed (broken); 2 with changes (+6 ~4 -2 outputs=1);
         1 no change (quiet)
```

Configs with changes come first, in the order they were given; the failed and
no-change ones follow together, by name. Each config line carries its counts:
`+` create, `~` update, `-/+` replace, `-` delete, then `move=`, `import=`,
`forget=`, `other=` and `outputs=`, leaving out zeros. Under it is the object
its addresses make:

- **`module.` goes.**
  `module.hosts["b.example"].module.boot_disk.terraform_data.this` is the
  path `hosts` → `b.example` → `boot_disk`.
- **A `for_each` key is an object key**, shown bare, as `b.example`. It
  keeps its quotes only where bare it would read as something else: a key
  that is exactly `-`, one starting `<masked`, one that is
  `(known after apply)`, one with leading or trailing whitespace, and an
  empty one. A masked
  key is bare (`<masked new data>#1`). **A `count` index is an array
  element**, drawn `-`, as in YAML. The table's `ADDRESS` column keeps
  Terraform's own syntax, `module.hosts["b.example"]`.
- **A resource's `type.name` goes when it is the only changed resource in
  its module instance**; its name only named the object it is in. Where
  the instance holds more than one, each keeps its name, qualified by type
  only where two share a name. A root resource keeps `type.name`.
- **The action sits on the node**, in parentheses, with any flags after
  it: `new one first` on a replace that creates before it destroys,
  `forgets old`, `importing`, `from <old address>` for a move, `deposed
  <id>`, and an `other` change's own actions. `no-op` and `read` changes
  are left out.
- **Outputs** are counted on the config line (`outputs=1` above) and
  left out of the tree. `--outputs` puts them last, under an `outputs`
  node, by name (`tfplan-view --width 80 --outputs s=sensitive.json`):

  ```text
  s  +1 ~3 -1 outputs=1
  ├── terraform_data.created  (create)
  ├── terraform_data.destroyed  (delete)
  ├── terraform_data.in_list  (update)
  ├── terraform_data.in_map  (update)
  ├── terraform_data.top  (update)
  └── outputs
      └── secret_out  (update)
  ```

  An output says how a config's results changed rather than what
  infrastructure changes, but another config reading it through remote
  state can change on its next apply, which is why the count stays.

The default view stops at the top-level module call, its key if it has
one, and one level more; everything deeper rolls up into that line, its
actions combined and counted, as in `disks  (create ×2)` or `disk  (create,
replace ×2)`. Where a rolled-up action carries flags, the actions are
separated by `;`. A root resource is one line.

The summary line always names the failed configs, even as `0 failed`, so a
failure never reads as "no changes".

`--group action` puts the actions on top with each config under them,
carrying that action's count, and the same object path under each config.
A node there does not repeat the action, but keeps its flags and its
count: `disks  (×2)`. Failed and no-change configs appear only in the
summary line.

`--detailed` hangs the values under each change. A create shows its
planned values; an update or a replace shows only what changes
(`tfplan-view --width 80 --detailed m=modules.json`, the first lines):

```text
m  +5 ~1 -1
├── hosts
│   ├── a.example  (update)
│   │   ├── input
│   │   │   └── tags
│   │   │       └── db  (added)
│   │   └── output = (known after apply)  (was set)
│   └── b.example
│       ├── boot_disk  (create)
│       │   └── input = b.example-boot
│       ├── disks
│       │   ├── -  (create)
│       │   │   └── input
│       │   │       ├── index = 0
│       │   │       └── size = 10
│       │   └── -  (create)
│       │       └── input
│       │           ├── index = 1
│       │           └── size = 10
```

- A map is a node per key, a scalar `key = value`. A map key is bare, as
  `a.example = a.example`, by the same rule as a `for_each` key: it keeps
  its quotes only where it is exactly `-`, starts `<masked`, is
  `(known after apply)`, has leading or trailing whitespace, or is empty,
  and a masked map key is its marker. A list never shows an index: an
  element that is a plain value shows the value, and one that is an object
  or a list is a `-` node.
- Left out, at any depth: `null`, `""`, `[]`, `{}`, and a container that
  is empty once they are gone. On a create, a value unknown until apply is
  left out too.
- An update shows `old → new`, a value `(added)` or `(removed)`, and a
  known value becoming `(known after apply)`; one that was a whole object
  or list is `(known after apply)  (was set)`. A value no side knows yet is
  left out.
- A replace shows the same, and marks every attribute in the plan's
  `replace_paths` `(forces replacement)`. It is `(replace)` when the old
  object goes first and `(replace, new one first)` otherwise
  (`--detailed e=every_action.json`):

  ```text
  ├── terraform_data.replaced  (replace)
  │   ├── id = 00000000-0000-4000-8000-000000000005 → (known after apply)
  │   ├── output = kept → (known after apply)
  │   └── triggers_replace = r1 → r2  (forces replacement)
  ├── terraform_data.replaced_cbd  (replace, new one first)
  ```

- **An element named by its `label`.** A list element, or a `count`
  instance, whose own top level has a non-empty string `label` is drawn
  `- <label>`, as `- ssh`, and its `label` line is left out. The `-`
  stays, so it still reads as an element. A changed label is
  `- http → https`, a masked one `- <masked new data>` (or
  `<masked old data>` on a removed element), and a label that would read
  as the tree's own text is quoted, as a value is (below). An element with no
  label, an empty one or one that is not a string stays `-`. Only `label`
  names an element; `name` and `id` do not.
- List elements are paired across the change by `label`, then `name`,
  then `id`, the first that every element carries with a different value
  each. A paired element that changes shows that key and its differences,
  as one changed element: `name = b.example  (changed)`, or, paired by
  `label`, on its node as `- ssh`. An element left
  unpaired on each side at the same index, as when its own key changes, is
  one element, as Terraform pairs a list by index:
  `name = b.example → b.renamed`. Lists whose elements have none of
  those keys, or whose key is masked, show whole elements `(added)` and
  `(removed)`.
- A delete or a forget shows no values; a move, an import and an `other`
  change show their planned values, as a create does.
- A masked value is `<masked old data>` on the prior side and
  `<masked new data>` on the planned side, bare, whatever its shape: a
  whole masked object is one marker, and a create shows
  `<masked new data>`.
- **A string value is bare**, as `device_name = sda` or
  `linode/ubuntu24.04 → linode/ubuntu26.04`, so the tree does not tell the
  string `"300"` from the number `300`; the table does. A value keeps its
  quotes only where bare it would read as the tree's own text: a value
  that is exactly `-`, one starting `<masked`, one that is
  `(known after apply)`, and one with leading or trailing whitespace. So
  a plan that holds the text `<masked new data>` shows
  `"<masked new data>"`. Keys follow the same rule, and an empty key is
  quoted too.
- A value masked on both sides that changed is
  `password = <masked old data> → <masked new data>`; one whose two real
  values are equal is unchanged and left out, as any unchanged value is.
  One that became empty is `<masked old data>  (removed)`, and one that
  was empty `<masked new data>  (added)` (`--detailed
  p=password_changes.json`, one list of three users, one password
  rotated):

  ```text
      └── one  (update)
          ├── input
          │   └── -
          │       ├── name = a.example  (changed)
          │       └── password = <masked old data> → <masked new data>
          └── output = (known after apply)  (was set)
  ```

- A value that is empty is left out even when it is marked sensitive: it
  has nothing to hide, so it is never shown masked.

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
or `DIR/<name>.failed`, or a plan whose `errored` is true), **no change**
(it planned and nothing changes), or its changes. A failure never reads as
no change.

| Action | From the plan's `actions` |
| --- | --- |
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
value is shown as a fixed string, `<masked old data>` in a prior value and
`<masked new data>` in a planned one (and in an address, an output or
anywhere else with no prior side), never as its length or a hash; a
masked map key is `<masked new data>#1`, `<masked new data>#2`, and so
on. A prior value's key reads the same where the planned value holds that
key too, so an unchanged key pairs with itself; a key only the prior
value holds is `<masked old data>#1`, and so on.

**A prior value is kept for an update or a replace only**, so the tree can
show what changes. A create, a delete, a move, an import and a forget keep
no `before` value, so a deleted resource's prior state has nowhere to
appear. **Each side is masked by its own marks, and nothing reconciles
the two**: `before_sensitive` says what to mask in the prior value,
`after_sensitive` what to mask in the planned one. What a side's marks
mask is remembered on the same terms, so a rotated password's old value
is masked wherever else the plan copies it. Where a path is masked on
both sides, the two real values are compared while both are in hand, and
only the answer, equal or not, is kept: it is what lets the tree leave an
unchanged secret out. List elements are compared as the tree pairs them,
so a secret in an element that moved to another index is compared with
itself.

Both values are masked by two rules, and either alone leaks on real
plans:

- **By mark.** Anything a side's own marks (`before_sensitive` or
  `after_sensitive`) mark, at any depth; a list whose marks are a different
  length from it, or a value whose marks have a different shape, where those
  marks mark anything; and the whole value of an output that is marked or
  declared `sensitive`. Where a value is masked, what the plan says is unknown
  under it is reduced to one true or false. A marked value that is empty
  (`null`, `""`, `[]`, `{}`, or a container holding only those) is not masked
  and gets no `--explain-masking` entry: it is kept empty, its keys dropped,
  and left out like any empty value.
- **By value.** In every config of the run, every value found under a mark,
  each side under its own marks, and every value and default of a variable
  declared `sensitive`, is remembered. Any string, map key or instance key
  that equals a remembered string is masked, and so is one containing a
  remembered string long enough to search for (below). A number is compared by
  value, so `8080`, `8080.0` and `"8080"` all match a sensitive `8080`. This
  catches the copies providers make into attributes nothing marks, such as a
  computed `output` derived from a sensitive `input`.

**A whole-marked output is masked, and nothing inside it is remembered.**
Where an output's mark falls on a whole object, map, list or set, or its
marks disagree with its shape, the output is masked by mark, but its keys
and leaves are not remembered for by-value matching; only a scalar output
is. An output is derived from values elsewhere in the plan, and a
sensitive source there is remembered where it is, so the output's own
leaves add little. Remembering them would turn every name in a sensitive
config map (host names, users, sizes) into a secret, masked wherever it
appears. Resources and sensitive variables are not read that way: a
provider's mark on a whole map or set, and a variable's object, map or
list value and default, are remembered leaf by leaf and key by key,
since they are sometimes the only place a secret appears.

A remembered string masks the strings containing it when it is
**secret-shaped and 6 characters or more**, or **any shape and 16 or
more**. It is secret-shaped when it holds a digit, any character other
than a letter or `. _ / -` (`!`, `:`, `=`, `+`, a space), or mixed case
inside a run of letters (base64). So `Pa55w0rd!xyz` inside
`postgres://app:Pa55w0rd!xyz@db/app` is masked, and so is the lower-case
passphrase `correcthorsebatterystaple` inside a command. A **plain name**
under 16 characters (`linode`, `harleydev.com`, `/etc/ssl/certs`) masks
only a string or key equal to it, so an ordinary value a provider keeps
under a mark does not blank every string it occurs in.

**Names are never masked by value.** A resource type or name, a module
name, an output name, an action and a resource's top-level attribute
names come from configuration, not from data, and Terraform marks none of
them. A nested attribute name is not exempt: the plan does not say which
keys below the top level are schema attributes and which are map keys,
so every deeper key takes the by-value rule.

An **instance key** (`for_each` or `count`) is data, and takes the
by-value rule. A masked key is `<masked new data>#1`, `<masked new data>#2`,
numbered by first appearance in the plan so that one key reads the same
in every address, and the address reads
`module.servers[<masked new data>#1].linode_instance.this`. A moved resource's
previous address is parsed and its keys are masked the same way, with the
same numbers, so it never shows a key the current address masks. One that
does not parse is masked whole.

A mask is always bare, and a plan value or key that spells a marker is
always quoted, so a mask never reads as plan text. The table quotes every
plan string; the tree quotes one only where bare it would read as the
tree's own text (*What it shows*).

`--explain-masking` lists every mask, one entry each, wrapped like the
rest of the output:

```text
Masked:
  s: terraform_data.copy value input.url: substring, collected from module.modules["a.example"].terraform_data.data after.input.settings (and 2 more)
  s: module.modules["a.example"].terraform_data.data value input.settings: mark
```

Each entry is the config, what was masked (a `value`, a map `key`, an
`instance key`, a `previous address` or a `deposed key`) and its path,
then the rule: `mark`, `exact`, `substring`, or `unparsed` for a previous
address masked whole. A by-value entry adds where the matching secret was
first collected, named after its config where another config held it,
as a resource's `before` or `after` path, an
`output.<name>`, a `var.<name>` value or a module variable's `default`,
and how many other places held it (a resource and path count once,
before and after together). Addresses are always shown masked, including
those of resources that do not change: their masked keys are listed too.
It never shows the secret, its length or a hash of it; a map key on that
path that would itself be masked is shown as `<masked new data>`.

What it cannot catch:

- a sensitive boolean, or a sensitive number of fewer than 3 digits, copied
  somewhere unmarked: neither is remembered, since every plan is full of
  them. Where they are marked they are masked;
- a secret transformed before it is copied (upper-cased, base64-encoded,
  hashed, split);
- a secret embedded in a longer string when it is under 6 characters, or a
  plain name under 16: only a string equal to it is masked;
- a secret embedded in a name: names are never masked by value;
- a secret inside a whole-marked output, copied unmarked somewhere else:
  an output's container is masked but not remembered, so only its source,
  where it is marked or declared sensitive, masks the copy;
- a map key, unless the whole map is marked: a mark on a value does not
  mark its key;
- a value passed to a child module's variable declared `sensitive`: the
  plan does not record module variable values, so only the marks the
  module propagates, and the variable's default, protect it;
- a secret that the provider and the plan never mark and no sensitive
  variable carries;
- a secret held in an unmarked attribute's previous value: an update or
  replace shows what an attribute was as well as what it becomes, so an
  unmarked previous value shows exactly as an unmarked new one does.

The flip side is that an ordinary value under a mark still masks every
value and key equal to it, and every value and key containing it when it
is secret-shaped: `linode/grub2` beside a password masks any string
holding it, and a host's own label kept under a mark masks that host's
`for_each` key. `--explain-masking` shows which marked path it came from.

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
