# The interactive interface

`tfplan-view --interactive` opens the plans' tree in a terminal window
you can move around in: open the parts you want to read, switch the
grouping and show the output changes without re-running.

## Install the extra

The interface is built on [Textual][textual], which the core does not
need, so it comes with the `tui` extra:

```sh
pipx install 'tfplan-view[tui] @ git+ssh://git@github.com/Harleypig-LLC/tfplan-view.git'
uv tool install 'tfplan-view[tui] @ git+ssh://git@github.com/Harleypig-LLC/tfplan-view.git'
```

From a checkout, `poetry sync --extras tui` installs it into the
development environment.

Without the extra, `--interactive` exits 2 and names the command to run:
`pip install 'tfplan-view[tui]'`.

[textual]: https://textual.textualize.io/

## Keys

| Key | Does |
|-----|------|
| `g` | switch the grouping between config-first and action-first |
| `o` | show or hide the output changes |
| `e` | expand every branch |
| `c` | collapse every branch to the top level |
| `q` | quit |
| up, down | move the cursor |
| shift+left | move to the parent |
| shift+up, shift+down | move to the previous or next sibling |
| space, enter | open or close the branch under the cursor |
| shift+space | open the branch under the cursor and its siblings, or close them all if any is open |
| `ctrl+p` | Textual's command palette |

The keys are listed along the bottom of the window, `g` as
`Group: config` or `Group: action` to say which grouping is showing.
The app opens with `--group` as given on the command line, with the output
changes shown if `--outputs` was given, and with every branch closed: one
line per config, or per action.

Each grouping keeps its own folds and cursor. The other grouping is built
the first time you switch to it and kept from then on, so switching back
brings back the first grouping as you left it. `o` adds or removes the
`outputs` branches in place, so everything else stays as it was.

A line wider than the window is not wrapped. The tree scrolls sideways
instead, with the scroll bar along its bottom edge or the mouse wheel
with shift held.

## What it shows

The tree reads exactly as the printed tree does with `--detailed`: the
same object paths, the same labels and the same values and differences
(see *What it shows* in the README). It always shows the values, so
`--detailed` changes nothing here and is still accepted.

- **Grouped by config**: the configs with changes first, in the order
  given, each with its counts; then the failed and no-change configs
  together, by name. A config that failed to plan reads `FAILED: did not
  plan` in red, and one with nothing to change reads `no change`.
- **Grouped by action**: each action that occurs, with its count, then
  each config carrying that action. Failed and no-change configs are only
  counted in the summary. When nothing changes in any config that
  planned, the tree says so in one line, naming the configs that failed
  if any did.

A branch shows `▶` after its label while it is closed and `▼` once open,
so every line at one depth starts in the same column, and the configs
start in the first.

Below the tree, set off by a rule, the summary counts the failed, changed
and no-change configs, for example `Summary: 1 failed; 10 with changes
(+18 ~15 …); 1 with no change`. It names no config, as the tree already
lists them; the printed summary line still does. The failed count is red
when anything failed. The summary has a background of its own, which
sets it apart from the key menu under it.

## Secrets and plan text

The interface is built from the same masked model as every other output,
so a secret shows as `<masked new data>` here too; *Plans contain secrets* in
the README says what is masked and what cannot be.

Every string from a plan is shown as written. A plan value that looks like
Textual markup, such as `[bold]`, appears as those characters rather than
styling the line, and control characters are escaped as they are in the
text output.
