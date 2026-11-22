# tfplan-view as a container: plans are read from a read-only mount at
# /plans and the tree is printed to stdout. The image holds no plan data
# and the program writes nothing, so it runs with --read-only.
#
#   docker build -t tfplan-view .
#   docker build --build-arg EXTRAS= -t tfplan-view:core .   # without tui

# One base for both stages: the venv built in the first is copied into the
# second, and its interpreter symlink must find the same Python there.
# Bump the tag and the digest together.
ARG PYTHON_IMAGE=python:3.14.10-slim-trixie@sha256:9aaa474097d094040649f2162a627c0049b408f52138d980916788d80f04802f

#############################################################################
FROM ${PYTHON_IMAGE} AS build

# The interactive interface is one extra; carrying it costs ~6 MB compressed.
ARG EXTRAS=tui

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    POETRY_NO_INTERACTION=1 \
    VIRTUAL_ENV=/opt/venv

# Poetry's version and hashes live in this file alone, shared with CI.
COPY .github/requirements/poetry.txt /tmp/poetry.txt
RUN pip install --require-hashes --no-deps -r /tmp/poetry.txt \
    && python -m venv --without-pip "$VIRTUAL_ENV"

WORKDIR /src

# Dependencies first, from the lock, so a source edit keeps this layer.
COPY pyproject.toml poetry.lock ./
RUN poetry sync --only main --no-root --compile ${EXTRAS:+--extras "$EXTRAS"}

COPY README.md LICENSE ./
COPY src ./src
RUN poetry build --format wheel \
    && pip --python "$VIRTUAL_ENV/bin/python" install --no-deps dist/*.whl

#############################################################################
FROM ${PYTHON_IMAGE}

LABEL org.opencontainers.image.title="tfplan-view" \
      org.opencontainers.image.description="A compact, grouped view of one or more Terraform/OpenTofu plans." \
      org.opencontainers.image.source="https://github.com/Harleypig-LLC/tfplan-view" \
      org.opencontainers.image.licenses="MIT"

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# Debian security fixes land before the base is rebuilt, so take the ones
# from the security pocket here. Only those: a full upgrade also pulls the
# point release (libc, openssl), ~30 MB of new layer for no scanned fix.
# dist-upgrade, so a fix that needs a new dependency is not held back.
# The base's pip is never used at run time; removing it drops it from the
# image and from every scan of it.
RUN apt-get update \
    && apt-get --simulate dist-upgrade \
       | awk '/^Inst / && /Debian-Security:/ { print $2 }' > /tmp/security \
    && if [[ -s /tmp/security ]]; then \
         xargs --arg-file=/tmp/security \
           apt-get install --yes --only-upgrade --no-install-recommends; \
       fi \
    && rm -rf /var/lib/apt/lists/* /tmp/security \
    && python -m pip uninstall --yes --root-user-action=ignore pip \
    && useradd --system --uid 10001 --user-group --no-create-home \
       --home-dir /nonexistent --shell /usr/sbin/nologin tfplan

COPY --from=build /opt/venv /opt/venv

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /plans
USER 10001:10001

ENTRYPOINT ["tfplan-view"]
