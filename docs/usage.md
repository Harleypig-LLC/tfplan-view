# Usage

Every flag, what a `SOURCE` may be, and what the exit status means.
`tfplan-view --help` prints the same flags in short. What the output
itself looks like is [What it shows](output.md).

```text
tfplan-view [--format tree|table] [--group config|action] [--detailed]
            [--outputs] [--interactive] [--explain-masking] [--no-color]
            [--ascii] [--no-wrap | --width N] [--version] SOURCE...
```

## Flags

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

`--outputs` shows output changes in the tree, under a node of that name,
and counts them as `outputs=N` on the config and action lines above it.
Without it the tree leaves them out and counts them on the summary line
only, which carries `outputs=N` either way. A config whose only change is
an output then reads `output changes only`, never `no change`, and is
still counted among the configs with changes. The table
always shows outputs and ignores the flag. `--interactive` starts with
them hidden unless `--outputs` is given, and its `o` key shows or hides
them.

`--interactive` opens the tree in a terminal interface, folded to one line
per config, with keys to switch the grouping and show the outputs; see
[The interactive interface](interactive.md). It shows what the printed
tree shows with `--detailed`, whether or not `--detailed` is given.
It shows the tree only, so `--interactive --format table` is a usage
error. Without the `tui` extra it exits 2 and names the command that
installs it. The plans are read first, so unreadable input still exits 1.

`--explain-masking` adds a section after the output listing everything
that was masked, the rule that masked it, and where the matching secret
was found; see [What is masked](secrets.md#what-is-masked). It follows
the printed output, so `--interactive --explain-masking` is a usage
error.

`--version` prints `tfplan-view` and its version, and exits 0.

## Sources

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

Reading saved plan files directly is tracked in
[#13 - accept saved plan files][i13].

An argument containing `=` is `NAME=PATH` or `NAME=!`; anything else is a
directory. Only the first `=` splits, so `NAME=a=b.json` reads the file
`a=b.json`, and a file literally named `!` is reachable as `NAME=./!`. A
config name may appear only once across all sources.

## Exit status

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

## From a wrapper script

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

[i13]: https://github.com/Harleypig-LLC/tfplan-view/issues/13
