# What it shows

What `tfplan-view` draws from a plan: the tree (the default), the table
(`--format table`), and the actions both of them name. Every example
here is real output from the plans under
[`tests/fixtures/plans/`](../tests/fixtures/plans/), run from that
directory. For the flags themselves see [Usage](usage.md); for what is
masked and why, see [Plans contain secrets](secrets.md).

## The tree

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
s  +1 ~3 -1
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
`forget=`, `other=` and, while output changes are shown, `outputs=`, leaving
out zeros. Under it is the object its addresses make:

- **`module.` goes.**
  `module.hosts["b.example"].module.boot_disk.terraform_data.this` is the
  path `hosts` → `b.example` → `boot_disk`.
- **A `for_each` key is an object key**, shown bare, as `b.example`. It keeps
  its quotes only where bare it would read as something else: a key that is
  exactly `-`, one starting `<masked`, one that is `(known after apply)`, one
  with leading or trailing whitespace, and an empty one. A masked key is bare
  (`<masked new data>#1`). **A `count` index is an array element**, drawn `-`,
  as in YAML. The table's `ADDRESS` column keeps Terraform's own syntax,
  `module.hosts["b.example"]`.
- **A resource's `type.name` goes when it is the only changed resource in
  its module instance**; its name only named the object it is in. Where
  the instance holds more than one, each keeps its name, qualified by type
  only where two share a name. A root resource keeps `type.name`.
- **The action sits on the node**, in parentheses, with any flags after
  it: `new one first` on a replace that creates before it destroys,
  `forgets old`, `importing`, `from <old address>` for a move, `deposed
  <id>`, and an `other` change's own actions. `no-op` and `read` changes
  are left out.
- **Outputs** are left out of the tree and counted on the summary line
  (`outputs=1` above). `--outputs` puts them last, by name, under a
  node labelled `output changes` and dimmed where colour is on, and
  counts them on the config and action lines above it. A module
  call's name cannot hold a space, so the label can never be a module's.
  Where resource changes sit above the node, a line holding only the
  connector sets the node apart. Both show in the tree that
  `tfplan-view --width 80 --outputs s=sensitive.json` prints:

  ```text
  s  +1 ~3 -1 outputs=1
  ├── terraform_data.created  (create)
  ├── terraform_data.destroyed  (delete)
  ├── terraform_data.in_list  (update)
  ├── terraform_data.in_map  (update)
  ├── terraform_data.top  (update)
  │
  └── output changes
      └── secret_out  (update)
  ```

  Without `--outputs`, a line whose only changes are outputs reads
  `output changes only`, dimmed like `no change`, and the config still
  counts among those with changes, as
  `tfplan-view --width 80 outs=outputs_only.json` prints:

  ```text
  outs  output changes only

  Summary: 0 failed; 1 with changes (outputs=3); 0 no change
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
failure never reads as "no changes". It names configs in the tree's order.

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
  `(removed)`; an element holding a masked value whose real value is
  unchanged is left out, as an equal element is.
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

## The table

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
│ broken │ FAILED    │                │                    │                   │
│ quiet  │ no change │                │                    │                   │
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
an index by number. Configs run in the tree's order, those with changes
first in the order given, then the failed and no-change ones by name, and
the summary line names them in that order too; actions keep the tree's
order. A failed or no-change config is a row of its own under `--group
config`, and only in the summary line under `--group action`.

When the table is wider than the width it wraps to, `DETAIL` narrows
first, as far as it can without cutting a word, so the address stays on
one line. If that is not enough, the widest column narrows a column at a
time: a cell breaks after a space, or after a dot between an address's
parts but never inside an index, and a word is cut only when nothing else
fits.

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
([The tree](#the-tree), above). The first lines of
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

## Actions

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

## Terraform and OpenTofu

OpenTofu plans (`tofu show -json`) render byte-for-byte the same as the
Terraform plans of the same configs, in every view; the tests check this
for every fixture. The fields that differ between the tools are ones the
output never shows: versions, the provider registry host, and Terraform's
`terraform_data.store` attribute, which is `null` there and so left out of
`--detailed` like any other `null`.
