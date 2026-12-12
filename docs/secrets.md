# Plans contain secrets

Plan JSON carries sensitive values in plain text, including those Terraform
masks on screen. Write plans somewhere only you can read, never commit them,
and delete them once rendered. `tfplan-view` never writes plan data to disk.

## What is masked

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
itself. In a list the tree cannot pair by key, an element holding a
secret is compared whole with the other side's elements, never by index:
it is unchanged only where an equal element is there, each element
pairing with one equal element at most.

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
tree's own text ([What it shows](output.md#the-tree)).

`--explain-masking` lists every mask, one entry each, wrapped like the
rest of the output (the first two entries of `tfplan-view
--explain-masking s=ordinary.json`):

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
