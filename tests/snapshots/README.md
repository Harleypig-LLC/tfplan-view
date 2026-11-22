# Tree and table snapshots

The expected output of `render_tree` (here) and of `render_table` (in
`table/`) for every fixture case under `tests/fixtures/plans/`, and for
`all` (every case in one run, plus a config named `broken` that failed to
plan). Each case has four files:
`<case>.<group>.txt` and `<case>.<group>.detailed.txt`, for `--group config`
and `--group action`. They are uncoloured, with Unicode glyphs, at a width
of 80 columns.

They are written from the Terraform plans. The OpenTofu plans under
`plans-tofu/` must render byte-for-byte the same, so one set covers both.

## Updating them

After an intended change to the output, rewrite them and review the diff:

```sh
UPDATE_SNAPSHOTS=1 poetry run pytest tests/test_render_tree.py -k test_snapshot
UPDATE_SNAPSHOTS=1 poetry run pytest tests/test_render_table.py -k test_snapshot
git diff tests/snapshots/
```

A new fixture case gets its snapshots the same way. A file here that no
test writes fails `test_every_snapshot_is_one_this_suite_writes`, and one
in `table/` fails `test_every_table_snapshot_is_one_this_suite_writes`.
