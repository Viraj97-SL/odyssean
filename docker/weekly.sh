#!/bin/sh
# Scheduler-agnostic weekly entry point: migrate, run the pipeline, build the snapshot.
# Exit codes are those of `odyssean run --weekly` (docs/runbooks/weekly-run.md).
# The email is only sent when ODYSSEAN_WEEKLY_SEND=true; otherwise it is prepared as a dry run.
set -eu

odyssean db migrate

if [ "${ODYSSEAN_WEEKLY_SEND:-false}" = "true" ]; then
    exec odyssean run --weekly --fail-on-source-failure --confirm "$@"
fi
exec odyssean run --weekly --fail-on-source-failure "$@"
