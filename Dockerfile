# syntax=docker/dockerfile:1
# Weekly snapshot image (T78). Base install plus the `postgres` extra only: no torch, ml, cv or LLM
# extras, so the image stays small and contains no CV tooling (THREAT_MODEL T-38).

FROM python:3.12-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.1 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_FROZEN=1
WORKDIR /app
# Dependencies first so this layer is cached until the lockfile changes.
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --no-dev --extra postgres --no-install-project --no-editable
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --no-dev --extra postgres --no-editable

FROM python:3.12-slim-bookworm AS runtime
ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    ATALANTA_DATA_DIR=/data \
    MPLCONFIGDIR=/tmp/matplotlib
RUN groupadd --system --gid 10001 atalanta \
    && useradd --system --uid 10001 --gid atalanta --no-create-home --shell /usr/sbin/nologin atalanta \
    && mkdir /data \
    && chown atalanta:atalanta /data
COPY --from=build --chown=atalanta:atalanta /app/.venv /app/.venv
COPY --chmod=0755 docker/weekly.sh /usr/local/bin/atalanta-weekly
USER 10001:10001
WORKDIR /data
VOLUME ["/data"]
# A run-to-completion job: the exit code is the health signal (docs/runbooks/weekly-run.md).
HEALTHCHECK NONE
ENTRYPOINT ["atalanta-weekly"]
