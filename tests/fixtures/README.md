# Test fixtures

Real plan JSON, produced by real Terraform and OpenTofu from the small
configs under [`configs/`](configs/). Nothing here is hand-written JSON:
every file under `plans/` and `plans-tofu/` is the output of
`show -json` on a saved plan, normalised as described below.

- `configs/<case>/stage1/` — the config applied first, into a throwaway
  local state.
- `configs/<case>/stage2/` — the changed config planned against that state.
  Where a case has none, stage1 is planned again.
- `configs/<case>/modules/` — module sources a case calls as
  `../modules/<name>`.
- `configs/versions.tf` — provider pins, copied into every stage's root.
- `plans/<case>.json` — Terraform `show -json` of the stage2 plan.
- `plans-tofu/<case>.json` — OpenTofu `show -json` of the same plan.
- `generate` — rebuilds both plan directories.

## The plans contain sensitive canaries on purpose

`sensitive` carries the strings `SENSITIVE-CANARY-1` to
`SENSITIVE-CANARY-8`, `ordinary` carries `SENSITIVE-CANARY-9`,
`whole_marks` carries `SENSITIVE-CANARY-10`, `list_growth` carries
`SENSITIVE-CANARY-11` to `-13`, and `password_changes` carries
`SENSITIVE-CANARY-20-…` to `SENSITIVE-CANARY-22-…`, one per user and
list, old and new, and `labels` carries `SENSITIVE-CANARY-30` to `-33`.
They
are sentinels, not secrets, and they are in the plans in plain text
because that is what real plan JSON does with a sensitive value. A test
asserts that none of them appears in any output. Grep for
`SENSITIVE-CANARY` rather than for one number, so a canary added later is
covered.

## Cases

**`every_action`** — every action a plan can carry, one resource each:

- `terraform_data.created` — `create`.
- `terraform_data.updated` — `update`: `input` changes.
- `terraform_data.destroyed` — `delete`: removed from config.
- `terraform_data.replaced` — `delete, create` (`-/+`):
  `triggers_replace` changes.
- `terraform_data.replaced_cbd` — `create, delete` (`+/-`):
  create-before-destroy.
- `local_file.replaced_file` — `delete, create`: a replace from a second
  provider.
- `terraform_data.unchanged` — `no-op`.
- `terraform_data.renamed_new` — `no-op` from a `moved` block, carrying
  `previous_address`.
- `data.local_file.read` — `read`, deferred to apply because it depends on
  a pending create.

**`sensitive`** — a sensitive variable flowing into attributes at three
depths, in `before` and `after`:

- `terraform_data.top` — the whole attribute; canary 1 before, 4 after.
- `terraform_data.in_map` — one key of a map; canary 2 before, 5 after.
- `terraform_data.in_list` — one field of one object in a list; canary 3
  before, 6 after.
- `terraform_data.destroyed` — the whole attribute; canary 7, before only.
- `terraform_data.created` — a list element in a map in a map; canary 8,
  after only.

A sensitive output, `secret_out`, carries canary 1 before and canary 4
after. Beside the `before`/`after` values the canaries also appear in
`variables` (every variable's value, plain text), `prior_state`,
`planned_values` and `output_changes`.

**A canary also appears where no `*_sensitive` field marks it.**
`terraform_data` copies `input` into `output`, and the prior state does not
carry the sensitivity across: `before.output` holds canaries 1, 2, 3 and 7
while `before_sensitive.output` is `{}`, `[{}, {}]` or absent. Both tools
do this. A masker that hides only the paths `before_sensitive` marks leaves
those values exposed; the fixture is kept as it is because real providers
do the same with computed attributes derived from a sensitive input.

**`empty_unknown`** — `""`, `[]` and `{}`, and values unknown until apply.
`random_id.pending` is created by this plan, so everything read from it is
unknown:

- `terraform_data.created` (create): empty string, list and map; a known
  value; an unknown value, top level and nested in a map.
- `terraform_data.becomes_unknown` (update): a known value becomes unknown.
- `terraform_data.empties_updated` (update): empties kept, one known value
  changes.
- `local_file.empty_content` (create): `content = ""`.
- outputs `unknown_out` (unknown) and `empty_out` (`[]`).

An unknown value is **absent** from `after` and marked `true` at the same
path in `after_unknown`; it is never a `null` in `after`.

**`modules`** — nested module addresses with `for_each` and `count` keys:

- `module.hosts["a.example"]` exists in state; its `instance`'s tags change
  (update), its `boot_disk` and `firewall` are no-op.
- `module.hosts["b.example"]` is new (create): `instance`, `boot_disk`,
  `firewall`.
- Each host calls `module.disks`, so the deepest addresses are
  `module.hosts["b.example"].module.disks.terraform_data.disk[0]` and `[1]`.
- Root `terraform_data.worker` goes from `count = 3` to `2`: `[0]` and `[1]`
  no-op, `[2]` delete.

**`forget_import`** — the two actions plans carry for state-only changes:

- `terraform_data.forgotten` — `forget`: a `removed` block with
  `destroy = false`.
- `random_id.imported` — `no-op` with `importing`: imported, and its config
  matches.
- `random_id.imported_replaced` — `delete, create` with `importing`:
  imported, and `keepers` forces a replace.

**`ordinary`** — ordinary values under a sensitive mark, as a real
provider keeps them ([#29 - masking blanked names][i29]). A sensitive
variable holds `terraform_data`, `data`, `modules`, `hosts`, `input` and
`example` beside canary 9, and is passed whole into `module.modules`, a
`for_each` over `a.example` and `b.example`. Each ordinary value equals or
is inside a resource type, a resource or module name, an output name, an
attribute name or an instance key elsewhere in the plan, and none of them
may mask it. Everything is a create, as stage1 is empty:

- `module.modules["a.example"].terraform_data.data` and its `b.example`
  twin — `input.settings` is marked whole.
- `terraform_data.copy` — `input.url` holds canary 9 inside a longer
  string, made `nonsensitive`, so nothing marks it and only the substring
  rule masks it; `input.plain` is made of the ordinary values and must
  show.
- outputs `hosts` (a map keyed by instance key) and `modules` (the keys).

**`whole_marks`** — a whole-marked output
([#31 - masking a whole-marked container][i31]), as a servers config's
`server_configs` output is. A local `servers` maps `a.example` and
`b.example` to a user and a size, and a sensitive variable `password`
holds canary 10. Everything is a create:

- `output.server_configs` — the whole map, declared `sensitive`, so its
  mark is `true` as a whole.
- `module.hosts["a.example"].terraform_data.this` and its `b.example`
  twin — the same keys as `for_each` keys; `input.user` is `admin`, and
  `input.password` (canary 10) is marked on its own.
- `terraform_data.accounts` — the users and sizes again, unmarked, and
  `input.login` with canary 10 inside a longer string, made
  `nonsensitive`.

None of the keys, users or sizes may be masked; the output, the password
and its unmarked copy must be.

**`list_growth`** — each side masked by its own marks. A
`terraform_data.db_users` list of `{name, password = sensitive(…)}`
grows from two users (`harleydev.com`, `harleypig.dev`) to three
(`harleypig.llc` added), so the two sides' mark lists differ in length.
`terraform_data.zones` is created in stage2, keyed `harleydev.com` and
holding `harleypig.dev`. Only the passwords may be masked or remembered:
the names, the key and the zone values show.

**`password_changes`** — which of two masked values changed.
`terraform_data.users` is a `for_each` over four lists of three users,
passwords sensitive. stage2 changes no password in `none` (a user is
renamed instead, so its element has no pair by name), one in `one`, two in
`multiple` and all three in `all`; only those show.

**`labels`** — elements named by their `label`
([#39 - name an element by its label][i39],
[#41 - the labelled fixture][i41]), as Terraform emits them:

- `terraform_data.firewall` — an object list of rules, each with a
  `label`. stage2 relabels `http` as `https`, which pairs by index, and
  adds `mariadb`; `ssh` is unchanged.
- `module.boot_disk` — a module called with `count`, holding one
  `terraform_data.this` whose `input` has a `label`. stage2 changes `[0]`'s
  size (update) and adds `[1]` (create). The lone resource's node is the
  instance's.
- `terraform_data.vault_rules` — a list whose labels are `sensitive`
  (canaries 30 to 32 before, 30, 31 and 33 after), so the elements pair by
  `name`. `a` is unchanged, `b` keeps its label and changes its ports,
  and `c`'s label changes.

**The module count instance cannot show a label here.** The tree names a
`count` instance by a `label` at the top level of the resource's own
attributes, and no resource of the pinned providers has one:
`terraform_data` has `id`, `input`, `output` and `triggers_replace`, and
no `random` or `local` resource has a `label` either (read with
`providers schema -json`, 2026-11-22). The instance therefore stays `-`,
with its label under `input`; a unit test on hand-built data covers the
label itself. Covering it from a real plan needs a credential-free
provider whose resource has a top-level `label`.

**`outputs_only`** — a plan whose only changes are outputs. stage2 keeps
`terraform_data.kept` as stage1 left it, so `resource_changes` holds a
single `no-op`, and changes the root outputs with plain values:

- `added` — `create`: `"here"`, new in stage2.
- `changed` — `update`: `"old"` to `"new"`.
- `removed` — `delete`: dropped from stage2.
- `kept` — `no-op`: `"same"` on both sides.

Each changed output has a different action, so grouped by action every
action line and every config line under it holds outputs only.

**`no_changes`** — one `terraform_data` planned against its own state.
`resource_changes` holds a single `no-op` entry; there is nothing to show.

Not covered here: a config that **fails to plan** (the summary line from
[#4 - compact tree output][i4]).
There is no plan JSON for one, so that case belongs to the caller's
wrapper, not to a fixture.

## Regenerating

```sh
tests/fixtures/generate                  # every case, both tools
tests/fixtures/generate --tool tofu      # one tool
tests/fixtures/generate modules          # one case
tests/fixtures/generate --workdir DIR --keep   # keep the scratch tree
```

It needs docker and network access to download the providers, and nothing
else: no credentials, no cloud provider. Each tool runs in a docker image
pinned by tag and digest in `generate`, as the invoking user, with only the
scratch directory mounted. Each stage1 is applied into a local state in
that scratch directory, never in the repository; the scratch directory is
created under `$TMPDIR` (else `/tmp`) unless `--workdir` names another,
and removed at the end unless `--keep` is given. A full run also deletes
fixtures for cases that no longer exist.

The two plan directories hold the same case names, so they are viewed one
at a time. `tfplan-view tests/fixtures/plans tests/fixtures/plans-tofu` is
refused with exit 2 (`config name 'empty_unknown' given more than once`);
to compare one case across the tools, name each source:

```sh
tfplan-view tf=tests/fixtures/plans/modules.json \
  tofu=tests/fixtures/plans-tofu/modules.json
```

To add a case, add `configs/<case>/stage1/` (and `stage2/` if the plan
should change something) and run `generate`.

Regeneration is diff-stable: two consecutive runs produce no diff. To bump
a tool, change its tag and digest in `generate` together; read the digest
with `docker buildx imagetools inspect <image>:<tag>`.

## What is normalised

`generate` rewrites each plan as indented JSON with sorted keys, then:

- **`timestamp`** (top level) is set to `2000-01-01T00:00:00Z`.
- **UUIDs** are replaced by `00000000-0000-4000-8000-<n>`, numbered in
  order of first appearance in the sorted document. `terraform_data` mints
  a random UUID `id` at apply; the same UUID maps to the same placeholder
  everywhere it appears, so `before.id` still equals `after.id` on a
  no-op.

Nothing else varies between runs. Paths are relative (`./replaced.txt`,
`../modules/host`), so no absolute path reaches a plan. Providers are
pinned exactly in `configs/versions.tf`. `null_resource` is not used: its
`id` is a random number, which a UUID rule cannot catch.

## Terraform 1.16.5 and OpenTofu 1.13.9 differ in these fields

Compared field by field across every case; the actions, addresses,
`before`/`after` values, `*_sensitive` and `after_unknown` are identical.

- `terraform_version` and `prior_state.terraform_version` — `1.16.5`
  against `1.13.9`: OpenTofu reports its own version under the same key.
- `applyable` and `complete` (top level) — Terraform only.
- `provider_name` and `configuration.provider_config.*.full_name` —
  `registry.terraform.io/hashicorp/…` against
  `registry.opentofu.org/hashicorp/…`.
- `terraform_data`'s `store` attribute — Terraform only, `null` here.
- `type` and `required` on each variable under `configuration` — OpenTofu
  only.

`format_version` is `1.2` in both. A renderer that keys on the provider's
short name, or strips the registry host, sees no difference.

[i4]: https://github.com/Harleypig-LLC/tfplan-view/issues/4
[i29]: https://github.com/Harleypig-LLC/tfplan-view/issues/29
[i31]: https://github.com/Harleypig-LLC/tfplan-view/issues/31
[i39]: https://github.com/Harleypig-LLC/tfplan-view/issues/39
[i41]: https://github.com/Harleypig-LLC/tfplan-view/issues/41
