#!/bin/sh
# Scheduler-agnostic weekly entry point: migrate, seed employers, run the pipeline, build the snapshot.
# Exit codes are those of `odyssean run --weekly` (docs/runbooks/weekly-run.md).
# The email is only sent when ODYSSEAN_WEEKLY_SEND=true; otherwise it is prepared as a dry run.
set -eu

odyssean db migrate
# A fresh DB has no employers, so every ATS connector would fetch nothing. Idempotent: a re-run
# reports duplicates and exits 0; a real failure (exit != 0) aborts under `set -e`.
odyssean employers seed

if [ "${ODYSSEAN_WEEKLY_SEND:-false}" = "true" ]; then
    exec odyssean run --weekly --fail-on-source-failure --confirm "$@"
fi
exec odyssean run --weekly --fail-on-source-failure "$@"
