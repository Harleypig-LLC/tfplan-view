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
| --- | --- |
| `g` | switch the grouping between config-first and action-first |
| `o` | show or hide the output changes |
| `e` | expand every branch |
| `c` | collapse every branch to the top level |
| `q` | quit |
| up, down | move the cursor |
| shift+left | move to the parent |
| shift+right | move to the parent's next sibling |
| shift+up, shift+down | move to the previous or next sibling |
| space, enter | open or close the branch under the cursor |
| click | open or close the branch clicked |
| double-click | open the branch clicked and everything below it, or close them all if it was open |
| shift+space | open the branch under the cursor and its siblings, or close them all if any is open |
| `ctrl+p` | Textual's command palette |

The keys are listed along the bottom of the window, `g` as
`Group: config` or `Group: action` to say which grouping is showing, and
`o` as `Show Outputs` or `Hide Outputs` to say what pressing it will do.
The app opens with `--group` as given on the command line, with the output
changes shown if `--outputs` was given, and with every branch closed: one
line per config, or per action.

Each grouping keeps its own folds and cursor. The other grouping is built
the first time you switch to it and kept from then on, so switching back
brings back the first grouping as you left it. `o` adds or removes the
`output changes` branches in place, with the `outputs=N` counts on the
config and action lines above them, and every fold is kept, inside those
branches too: a branch that was open when `o` hid it comes back open,
with whatever was open beneath it, and one that was closed comes back
closed. The cursor stays where it is, unless it was on one of those
branches or inside one as `o` hid it; then it moves to a line still
showing, and stays there when the branch comes back.

While the outputs are hidden, a line whose only changes are outputs
reads `output changes only`, dimmed like `no change`.

A line wider than the window is not wrapped. The tree scrolls sideways
instead, with the scroll bar along its bottom edge or the mouse wheel
with shift held.

## What it shows

The tree reads as the printed tree does with `--detailed`: the same
object paths, the same labels and the same values and differences (see
[What it shows](output.md)). It always shows the values, so `--detailed`
changes nothing here and is still accepted. It leaves out one line, which
the printed tree draws above the `output changes` branch. Every line in
this tree is a node the cursor stops on, so the branch is set apart only
by its dimmed label.

- **Grouped by config**: the configs with changes first, in the order
  given, each with its counts; then the failed and no-change configs
  together, by name. A config that failed to plan reads `FAILED: did not
  plan` in red, and one with nothing to change reads `no change`.
- **Grouped by action**: each action that occurs, with its count, then
  each config carrying that action. Failed and no-change configs are only
  counted in the summary. When nothing changes in any config that
  planned, the tree says so in one line, naming the configs that failed
  if any did.

A branch starts with `+` while it is closed and `-` once open. A line
that cannot open, such as a config with no change or one that failed,
starts with a blank as wide, so every line at one depth, branch or leaf,
starts its name in the same column.

Below the tree, the summary counts the failed, changed and no-change
configs, for example `Summary: 1 failed; 10 with changes (+18 ~15 …); 1
with no change`. It names no config, as the tree already lists them; the
printed summary line still does, in the tree's order, as the printed table
does. The failed count is red when anything failed. The summary has a
background of its own, different from both the tree above it and the key
menu under it, and no line sets it apart.

## Secrets and plan text

The interface is built from the same masked model as every other output,
so a secret shows as `<masked old data>` or `<masked new data>` here too;
[Plans contain secrets](secrets.md) says what is masked and what cannot
be.

Every string from a plan is shown as written. A plan value that looks like
Textual markup, such as `[bold]`, appears as those characters rather than
styling the line, and control characters are escaped as they are in the
text output.
