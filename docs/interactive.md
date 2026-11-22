# The interactive interface

This interface is available once `--interactive` is wired into the
command line (#8); until then, `--interactive` exits 2 saying it is not
implemented yet.

`tfplan-view --interactive` opens the same tree the text output prints, in
a terminal window you can move around in: switch the grouping and the
detail without re-running, and fold away the parts you have read.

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
| `d` | switch between the compact and the detailed view |
| `e` | expand every branch |
| `c` | collapse every branch to the top level |
| `q` | quit |
| up, down | move the cursor |
| shift+left | move to the parent |
| shift+up, shift+down | move to the previous or next sibling |
| space, enter | open or close the branch under the cursor |
| shift+space | open or close the branch under the cursor and all below it |
| `ctrl+p` | Textual's command palette |

The keys you are most likely to need are listed along the bottom of the
window. The app opens with `--group` and `--detailed` as given on the
command line, and with every branch expanded.

Switching the grouping or the detail keeps what you folded: a branch you
closed stays closed, and the cursor stays on the line it was on, wherever
that line still exists. Switching the grouping twice brings back the
first grouping as you left it.

A line wider than the window is not wrapped. The tree scrolls sideways
instead, with the scroll bar along its bottom edge or the mouse wheel
with shift held.

## What each view shows

The tree nests exactly as the text output does (see *What it shows* in the
README), one line per node:

- **Grouped by config**: each config, with its counts, then its actions,
  then its module path (a module call's name, then its `for_each` or
  `count` key), then the resources and outputs changed at that level.
  A config that failed to plan reads `FAILED: did not plan` in red, and a
  config with no changes reads `clean`.
- **Grouped by action**: each action that occurs, with its count, then
  each config carrying that action, then the module path and resources as
  above. Failed and clean configs are named only in the summary. When
  nothing changes in any config that planned, the tree says so in one
  line, naming the configs that failed if any did.

Each resource is one node, labelled as in the text tree: its name and
index, the change's flags in parentheses (`-/+`, `forgets old`, `from
<old address>`, …) and, for an update or replace, the names of the
attributes that change.

**Compact** stops at the resource. **Detailed** gives each resource its
known planned values as child nodes, `path = value`, leaving out empty and
unknown values just as `--detailed` does.

Below the tree, the summary line names the failed, changed and clean
configs, the failed count in red when anything failed, and a line under it
says which grouping and view are showing.

## Secrets and plan text

The interface is built from the same masked model as every other output,
so a secret shows as `(sensitive)` here too; *Plans contain secrets* in
the README says what is masked and what cannot be.

Every string from a plan is shown as written. A plan value that looks like
Textual markup, such as `[bold]`, appears as those characters rather than
styling the line, and control characters are escaped as they are in the
text output.
