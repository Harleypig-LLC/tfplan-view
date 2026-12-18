# CI

<!-- BEGIN GENERATED CI DESCRIPTION -->

This section is generated from the workflow files in `.github/workflows/`. Do
not edit between the two marker lines: a change here is refused the next time
it is regenerated. Anything outside the markers is kept as written. Each
workflow's file digest below goes out of date with any change to that file,
including a change to a step this section does not describe.

## What CI does

- When a pull request is opened, updated with new commits or reopened →
  - the "CI / ci" check runs
  - the "Image / image" check runs
  - the "Image / publish" check runs (after "image" finishes; only when its
    condition holds)
- When commits are pushed to `main` or `release/**` →
  - the "CI / ci" check runs
- When a tag matching `v*` is pushed →
  - the "Image / image" check runs
  - the "Image / publish" check runs (after "image" finishes; only when its
    condition holds)

## Details

### CI (`ci.yml`)

File digest: `sha256:75bfe847bdd1bc3d`

Runs on:

- `pull_request`
- `push`
  - Branches: `main` and `release/**`

#### ci (`ci`)

### Image (`image.yml`)

File digest: `sha256:4ab3f6b7c8d3fb3a`

Runs on:

- `pull_request`
- `push`
  - Tags: `v*`

#### image (`build`)

#### publish (`publish`)

- Waits on: `build`
- Runs only when: `startsWith(github.ref, 'refs/tags/v')`

<!-- END GENERATED CI DESCRIPTION sha256:0c0c6595c3e3adc2 -->
