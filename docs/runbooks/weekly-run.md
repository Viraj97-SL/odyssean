# Runbook: weekly run (container or any scheduler)

The weekly job is one command, `odyssean run --weekly`. It runs the pipeline (ingest, normalise,
de-duplicate, enrich), then builds the snapshot and prepares the email. The Docker image wraps it
in `odyssean-weekly`, which first runs `odyssean db migrate` so a new image upgrades its own
database. Nothing in the image schedules itself: use cron, a systemd timer, Kubernetes CronJob,
Railway cron or GitHub Actions to start it once a week, after the week has ended (Monday morning).

```bash
docker build -t odyssean .
docker run --rm --env-file .env -v odyssean-data:/data odyssean           # dry run: prepares the email
docker run --rm --env-file .env -v odyssean-data:/data -e ODYSSEAN_WEEKLY_SEND=true odyssean
```

or `docker compose run --rm weekly` with `docker-compose.example.yml`. Extra arguments are passed
to `odyssean run --weekly` (for example `--source greenhouse`).

The image holds the base install and the `postgres` extra only (no torch, ml, cv or LLM extras). It
runs as a non-root user (uid 10001), keeps everything under `/data` (SQLite by default; set
`ODYSSEAN_DATABASE_URL` for PostgreSQL) and needs no API keys for the default sources.

## Exit-code contract

The container is a run-to-completion job, so the exit code is the health signal. A scheduler
should alert on any non-zero code and treat zero as success.

| Code | Meaning | Typical action |
|------|---------|----------------|
| 0 | The run succeeded and the snapshot was built (or, on the first run of a new database, there was nothing to report yet; see below). The email was sent only if `ODYSSEAN_WEEKLY_SEND=true`; otherwise it was prepared and nothing left the machine. | None. |
| 1 | Hard failure: a pipeline stage failed, any source failed (the weekly entry passes `--fail-on-source-failure`), the database is not ready or locked by another run, a send failed, or configuration is missing (for example no recipients with sending on). | Read the run summary in the logs, or `odyssean report last`. |
| 2 | Usage error: an unknown source or a bad option. | Fix the command. |
| 3 | Policy refusal, nothing published: a forced source is not eligible, a source's terms review is overdue and was forced, no section of the week clears the cell rule (`ODYSSEAN_SNAPSHOT_MIN_CELL`; the old total floor is gone, ADR-0008), or the validation gate failed (NaN, overlapping chart labels, a weekly median far from the rolling one, personal data in the text). | The message names the check. No snapshot files are left behind. Often the right response is to skip the week or run the review in `tos-review.md`. |

**First run on a new database.** The weekly snapshot reports the last complete ISO week, which is
empty when the database is new (everything was first seen this week). When that week has no open
postings and no snapshot was ever built, the run exits 0 after the pipeline, prints `nothing to
report yet`, builds no snapshot and sends no email (not even with `ODYSSEAN_WEEKLY_SEND=true`). The
next weekly run reports normally. An empty week once a snapshot exists is still an anomaly and
exits 3 as above. `odyssean snapshot build --week W` is unchanged and still exits 3 on an empty week.

Exit 0 also means the run report row exists, so a separate freshness probe is
`odyssean report last` (exit 1 when no run was ever stored). A dry run
(`odyssean run --weekly --dry-run`) fetches and prints counts only and builds nothing.

A build never leaves a half-written snapshot: it writes to a temporary directory and renames it on
success. Concurrent runs are refused with exit 1 by the run lock.


## Resuming, locks and monitoring (SPEC-004)

- **Progress.** Logs go to stderr as JSON lines (`ODYSSEAN_LOG_FORMAT=text` for a terminal) and carry
  `run_id`, `source` and `stage`. Each source logs `source progress` per page and batch. In another
  shell, `odyssean runs list` and `odyssean runs show RUN_ID` show the sources and the event
  timeline of a run that is still going.
- **A container was killed.** Postings fetched so far are stored. The run lock lapses 30 minutes
  after the last heartbeat (`ODYSSEAN_RUN_LEASE_MINUTES`) and the next run takes it over, marking
  the dead run `abandoned`. To continue it without refetching finished sources:
  `odyssean run --resume RUN_ID` (the id is in `runs list`). To free the lock immediately:
  `odyssean runs unlock --force`. A degraded source is not retried on resume.
- **Alerts.** `ODYSSEAN_ALERT_ON_FAILURE=true` emails the configured recipients when a run fails
  or degrades (run id, status and error types only; not held back by `ODYSSEAN_EMAIL_DRY_RUN`).
  `ODYSSEAN_HEALTHCHECK_URL` is pinged at `/start`, on success and at `/fail`, so a run that never
  starts or never ends is caught by the monitor too.
- **Tracing.** `uv sync --extra otel` and set `OTEL_EXPORTER_OTLP_ENDPOINT` to export spans for
  run, source and stage. Without the endpoint nothing is imported.
- **Threads.** Blocking work that a connector starts with `to_thread` cannot be cancelled by the
  per-source deadline; the deadline stops waiting for it, the client's socket timeout ends it and
  `ODYSSEAN_IO_THREADS` caps how many run at once.
