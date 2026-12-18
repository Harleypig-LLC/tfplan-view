# tfplan-view workflow

**Version:** v0.1.0

How issue and configuration reviews treat this repository. How work is
done here is in `CONVENTIONS.md`.

## Kept divergences

Differences from the generic agent conventions that this repository keeps
on purpose, so a configuration comparison does not raise them again. Each
was kept by the maintainer on 2026-12-17 (#68 - CI hardening and
conventions).

### git

kind: rule
local: .claude/CONVENTIONS.md
means: branches are named `feature/<n>-<slug>`: a fixed `feature` prefix
  and a few words describing the change, in place of a work-type prefix
  and random words. The issue number `<n>` sits where the generic name
  puts it, so it is not part of the difference. A branch name here says
  what the change is.

### qa

kind: rule
local: .claude/CONVENTIONS.md
means: `/code-review` runs on the diff before every merge, with no
  opt-out: a pull request here cannot skip the review by recording a
  reason.
