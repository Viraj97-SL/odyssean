#!/bin/sh
# Scheduler-agnostic weekly entry point: migrate, run the pipeline, build the snapshot.
# Exit codes are those of `atalanta run --weekly` (docs/runbooks/weekly-run.md).
# The email is only sent when ATALANTA_WEEKLY_SEND=true; otherwise it is prepared as a dry run.
set -eu

atalanta db migrate

if [ "${ATALANTA_WEEKLY_SEND:-false}" = "true" ]; then
    exec atalanta run --weekly --fail-on-source-failure --confirm "$@"
fi
exec atalanta run --weekly --fail-on-source-failure "$@"
