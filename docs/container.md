# The container image

An image is published to `ghcr.io/harleypig-llc/tfplan-view` for every
release, tagged with the version: the git tag `v1.0.0` publishes the image tag
`1.0.0`. `latest` is the highest stable release: a pre-release such as
`1.2.0-rc1`, or a fix to an older line released after a newer one, gets its
version tag alone. An image is published only for a tagged commit that passed
the `ci` check, so an older line is fixed on a `release/<line>` branch, such
as `release/1.0`, whose pushes run CI. It carries the `tui` extra, runs as a
non-root user, and holds no plan data. Mount the plans directory at `/plans`,
read-only, because plans hold secrets:

```sh
docker run --rm --read-only -v "$PWD/plans:/plans:ro" \
  ghcr.io/harleypig-llc/tfplan-view /plans
```

`--read-only` is optional; `tfplan-view` writes nothing, so it costs
nothing. The working directory is `/plans`, so `NAME=PATH` sources can be
relative to it:

```sh
docker run --rm --read-only -v "$PWD/plans:/plans:ro" \
  ghcr.io/harleypig-llc/tfplan-view account=account.json domains=!
```

`--interactive` needs a terminal, so add `-it`:

```sh
docker run --rm -it --read-only -v "$PWD/plans:/plans:ro" \
  ghcr.io/harleypig-llc/tfplan-view --interactive /plans
```

**Pin by digest** where the result matters, such as a CI job or a wrapper
script, so a re-pushed tag cannot change what runs. Each release's
workflow summary prints its digest, or read it from the registry, then
use it in place of the tag:

```sh
docker buildx imagetools inspect ghcr.io/harleypig-llc/tfplan-view:1.0.0
docker run --rm --read-only -v "$PWD/plans:/plans:ro" \
  ghcr.io/harleypig-llc/tfplan-view@sha256:<digest> /plans
```

While the repository is private, so is the image: `docker login ghcr.io`
with a token that has `read:packages` first.

To build it locally, `docker build -t tfplan-view .`; add
`--build-arg EXTRAS=` for an image without the `tui` extra.
