# SPEC-004: Data persistence, analytics store and run observability
| Field | Value |
|---|---|
| Status | Approved (maintainer request, 2026-12-13) |
| Owner | Repo maintainer |
| Created / Updated | 2026-12-13 / 2026-12-13 |
| Related | SPEC-001 (NFR-3, NFR-4, FR-28, FR-31, FR-33, FR-37); ADR-0009 (incremental persistence and resume), ADR-0010 (analytics schema), ADR-0011 (observability); THREAT_MODEL |

## 1. Problem
A production weekly run (`odyssean run --weekly` on Railway against PostgreSQL) fetched with no visible output for more than 45 minutes. Three causes, all verified in the code:

- `_fan_out` collects every posting of every source in memory and writes nothing until all sources have finished. A crash, an out-of-memory kill or a platform restart late in the run loses everything fetched so far, and the next run starts from zero.
- `configure_logging` exists but nothing calls it, so INFO progress ("source started") reaches no handler. The only signal is the final summary.
- Only the latest per-source status and one run report are stored. There is no per-run timeline, no per-source history and no alert when a weekly run fails or degrades.

The maintainer also wants every data point (role, skills, salary, company, week) kept in a form that supports later analysis. Today skills live in a JSON column, salary is overwritten on the job row, repeat sightings only move `last_seen_at`, and weekly aggregates exist only as files.

Who is hurt: the maintainer (cannot see or trust a long run, loses work on a crash, cannot query history), and any self-hoster running a large employer list.

## 2. Goals and success metrics
- G1: A crash at any point of a run loses at most one batch of postings; `odyssean run --resume <run_id>` finishes the run without re-fetching finished sources. Metric: AC-1 to AC-6.
- G2: A run's memory use does not grow with the number of postings fetched (bounded by the batch size). Metric: AC-7.
- G3: Every analysis dimension is queryable in SQL on SQLite and PostgreSQL: skills, per-run observations (salary, open/closed), weekly snapshot metrics, companies. Metric: AC-8 to AC-13.
- G4: A maintainer can see, while a run is in progress and afterwards, where it is: per source and per stage, with counts and timings, in the logs, in the database (`odyssean runs show`) and optionally in an OTLP backend. Metric: AC-14 to AC-20.
- G5: A failed or degraded weekly run notifies the maintainer without anyone watching. Metric: AC-18, AC-19.

## 3. Non-goals
- LLM tracing (LangSmith, Langfuse). The weekly run makes no LLM call. If tracing is ever wanted it is added for the LLM-gated client only (ADR-0011); nothing is built for it now.
- A metrics server, Prometheus endpoint, dashboard UI or log shipper. OTLP export covers external tooling.
- Retrying individual pages inside a connector, or resuming a source from the middle of a source (a source is the unit of resume).
- Publishing any new figure. Suppressed snapshot cells are stored flagged and never published (FR-9).
- Automatic resume on start (ADR-0009 chooses an explicit flag).

## 4. Users and stories
- As the maintainer, I want postings written to the database as they are fetched so that a crash does not lose a 45-minute fetch.
- As the maintainer, I want to resume a crashed run so that finished sources are not fetched again.
- As the maintainer, I want INFO progress per page or batch so that I can tell a slow source from a stuck one.
- As the maintainer, I want `odyssean runs show <run_id>` so that I can read the run timeline and per-source table after the fact.
- As the maintainer, I want an email (or a healthchecks.io alert) when the weekly run fails or degrades so that I do not have to look.
- As an analyst, I want skills, salary observations, companies and weekly snapshot metrics in normalised tables and views so that I can query trends over time.
- As a self-hoster, I want observability to cost nothing and need no account unless I turn it on.

## 5. Functional requirements
| ID | Requirement (MUST/SHOULD/MAY) | Priority |
|---|---|---|
| **Phase 1: incremental persistence and resume** | | |
| FR-1 | The runner MUST write fetched postings to `raw_posting` as they are fetched, one short transaction per page or batch (a batch is at most `ODYSSEAN_FETCH_BATCH_SIZE` postings and never spans a page boundary), tagged with `run_id` and `source`. Each posting MUST be PII-stripped before its write (FR-15 of SPEC-001) and carry `retain_until` as before. | P0 |
| FR-2 | A `run_source` table MUST hold one row per (run, source) with status (`pending`, `running`, `ok`, `degraded`, `failed`, `skipped`), pages, postings, `complete`, `started_at`, `finished_at`, `error_type` and `error_message`. It MUST be updated at each batch so a watcher sees progress. | P0 |
| FR-3 | Pipeline stages MUST read the run's postings from the database, not from memory. `StageContext` carries no postings; it carries the run id, the clock and per-source completeness read from `run_source`. | P0 |
| FR-4 | `odyssean run --resume <run_id>` MUST continue a run that is `failed`, `abandoned` or stale `running`: it skips sources already `ok`, `degraded` or `skipped` for that run, discards and re-fetches the partial rows of sources that were `pending`, `running` or `failed`, then runs every stage again (stages are idempotent). A run that finished `ok` MUST be refused. | P0 |
| FR-5 | A crashed run MUST NOT block the next run beyond its lease. The lease MUST be short (default 30 minutes, `ODYSSEAN_RUN_LEASE_MINUTES`) and kept alive by a background heartbeat while the run is alive; a run whose process died is taken over by the next run once the lease lapses and is marked `abandoned`. | P0 |
| FR-6 | The runner MUST NOT hold all postings in memory: it holds at most one batch per active source, and stages read in bounded chunks. | P0 |
| **Phase 2: analytics store** | | |
| FR-7 | A normalised `skill` table (stable id, canonical name, category, ESCO URI) and a `job_skill` table (job, skill, evidence, source, confidence) MUST be filled by the enrichment stage. `job_enrichment.skills` is kept for compatibility. Existing rows MUST be back-filled by the migration. | P0 |
| FR-8 | A `job_observation` table MUST hold one row per (run, job) where the job was seen (salary fields as posted at that time, `is_open`, source, `seen_at`) and one `is_open = false` row when a run closes a job. | P0 |
| FR-9 | `snapshot` (week, run, build time, parameters) and `snapshot_metric` (snapshot, metric, up to two dimension/key pairs, value, n, suppressed) MUST be written by every successful snapshot build. Suppressed cells are stored with `suppressed = true` and no value, and are never published. | P0 |
| FR-10 | Every job's company MUST resolve to a `company` row (keyed by `company_norm`) and, when a registered employer matches, to its `employer_id`. `job.employer_id` MUST be filled where it is determinable. | P1 |
| FR-11 | The migration MUST create the SQL views `v_job_full` (job, enrichment, employer, company, skills) and `v_role_skill_salary`, valid on SQLite and PostgreSQL. | P0 |
| FR-12 | Migrations 0004 onward MUST have working downgrades, be tested on SQLite (upgrade, downgrade, upgrade) and have PostgreSQL tests that run when `ODYSSEAN_TEST_POSTGRES_URL` is set. | P0 |
| **Phase 3: observability** | | |
| FR-13 | The CLI MUST configure logging at start (nothing did before). `ODYSSEAN_LOG_FORMAT` selects `json` (default) or `text`. Every line carries `run_id`, `source` and `stage` when bound. The runner MUST log INFO progress at every page or batch with source, page, cumulative postings and elapsed seconds. | P0 |
| FR-14 | A `run_event` table MUST record the run, source and stage lifecycle (started, finished, failed, resumed) with timestamps, status and small counts. A failure to write an event MUST be logged and MUST NOT stop the run. | P0 |
| FR-15 | `odyssean runs list` and `odyssean runs show <run_id>` MUST show recent runs, and the timeline plus per-source table of one run. | P0 |
| FR-16 | When a run fails or degrades, and `ODYSSEAN_ALERT_ON_FAILURE` is true (default false), the system MUST send an email through the existing delivery settings. The email names the run, status, failed and degraded sources with error types; it holds no URLs, posting text or secrets. | P1 |
| FR-17 | When `ODYSSEAN_HEALTHCHECK_URL` is set, the runner MUST ping `<url>/start` at start and `<url>` on success or `<url>/fail` on failure or degradation (healthchecks.io convention). A ping failure MUST be logged and ignored. The URL is a secret and is never logged. | P1 |
| FR-18 | An optional extra `otel` MUST export spans for run, source and stage over OTLP when `OTEL_EXPORTER_OTLP_ENDPOINT` is set and the extra is installed; otherwise tracing is a no-op that imports nothing. | P1 |
| FR-19 | No log line, event, span attribute, alert or ping may contain secrets, URLs with credentials, posting text or personal data. | P0 |

## 6. Acceptance criteria
- AC-1 (FR-1): Given a source that yields 250 postings over three pages with a batch size of 100, When it is fetched, Then `raw_posting` receives rows in at least three separate transactions, and rows from the first batch are visible to another connection while the fetch is still running.
- AC-2 (FR-1): Given a posting whose description holds an email address, When it is written, Then the stored payload holds none and `retain_until` equals `fetched_at` plus the retention period.
- AC-3 (FR-2): Given a run over three sources (ok, failing, missing credentials), When it ends, Then `run_source` has three rows with statuses `ok`, `failed`, `skipped`, and the counts match the report.
- AC-4 (FR-3): Given a connector that is replaced by a stub after the fetch, When the stages run, Then the clean layer is still built from the stored rows.
- AC-5 (FR-4): Given a run that crashed after source A finished and while source B was running, When it is resumed, Then A is not fetched again, B's partial rows are discarded and B is re-fetched, the stages run, and the final job counts equal those of an uninterrupted run. And Given a run that finished `ok`, Then `--resume` is refused with exit 1.
- AC-6 (FR-5): Given a run killed without cleanup with a 30 minute lease, When a new run starts after 31 minutes, Then it takes over and the old run is `abandoned`; and When it starts after 10 minutes, Then it is refused. And Given a live run, Then the heartbeat keeps the lease from lapsing while a source takes longer than the lease.
- AC-7 (FR-6): Given a source that yields 20,000 postings, When fetched with a batch of 500, Then no more than 500 postings are held by the fetch at any time (asserted on the sink's high-water mark).
- AC-8 (FR-7): Given an enriched job with three skills, Then `job_skill` has three rows pointing at `skill` rows with canonical names; and Given a database migrated from 0003 that already holds enriched jobs, Then upgrading to 0005 fills `skill` and `job_skill` from `job_enrichment.skills`.
- AC-9 (FR-8): Given a job seen in two runs with different salaries, Then `job_observation` has two rows with the two salaries while `job` keeps the first; and Given a run that closes a job, Then an `is_open = false` row exists.
- AC-10 (FR-9): Given a snapshot build for a week, Then `snapshot` has one row for it and `snapshot_metric` holds its breakdown, salary, skill, company and source rows; suppressed cells have `suppressed = true` and `value`, `n` NULL; the published files are unchanged by storing.
- AC-11 (FR-10): Given jobs from a company registered as an employer, Then each has a `company` row linked to the employer and `job.employer_id` is set.
- AC-12 (FR-11): Given a populated database, Then `v_job_full` returns one row per job with its skills and `v_role_skill_salary` returns per role family and skill the job count and average annual GBP midpoint; both run on SQLite and PostgreSQL.
- AC-13 (FR-12): Given a fresh database, Then upgrade to head, downgrade to 0003 and upgrade to head all succeed and the schema matches `storage.tables`.
- AC-14 (FR-13): Given `ODYSSEAN_LOG_FORMAT=json`, Then each line is JSON with `run_id`, `source` and `stage`; given `text`, Then lines are human-readable and carry the same fields. And a run that fetches three pages logs at least three progress lines for the source.
- AC-15 (FR-13): Given a CLI invocation, Then logging is configured before the run starts (the first progress line appears before the run ends).
- AC-16 (FR-14): Given a run, Then `run_event` holds run started and finished, a start and finish per source and per stage, in order; and Given the events table is unwritable, Then the run still completes and a warning is logged.
- AC-17 (FR-15): Given stored runs, Then `runs list` shows them newest first and `runs show <id>` prints the timeline and the per-source table; an unknown id exits 1.
- AC-18 (FR-16): Given the setting is on and a run degrades, Then one email is sent with the run id and the source error types and no URL; Given the setting is off (default), Then no email is sent.
- AC-19 (FR-17): Given a healthcheck URL, Then a start ping and a success ping are sent for a good run and a fail ping for a failed or degraded one; a failing ping is logged without the URL and the run is unaffected.
- AC-20 (FR-18): Given the extra is installed and the endpoint is set, Then spans named for run, source and stage are exported with run, source and stage attributes; Given neither, Then no opentelemetry module is imported.
- AC-21 (FR-19): Given secrets and emails in an error message, Then none reaches an event, a log line, an alert or a span.

## 7. Non-functional requirements
| ID | Category | Requirement |
|---|---|---|
| NFR-1 | Performance | Per-batch writes are bulk inserts; a 100-posting batch commits in well under a second on SQLite. Heartbeat and event writes are single-row. The migration back-fill reads `job_enrichment` in chunks. |
| NFR-2 | Security / privacy | PII stripping stays before the first write. The new tables hold no description text, no personal data and no URLs with credentials. Healthcheck URL and OTLP headers are secrets: redacted in `config show`, never logged. Snapshot suppression is not weakened (FR-9). |
| NFR-3 | Reliability | Every write is transactional. Resume is idempotent: resuming twice gives the same data. An observability failure (event write, ping, span export, alert) never fails the run. A lost lock still stops the run. |
| NFR-4 | Observability | This spec is the observability work itself; see FR-13 to FR-19. |
| NFR-5 | Cost | No LLM call, no paid service. OTLP and healthchecks are optional and off by default. |
| NFR-6 | Portability | SQLite and PostgreSQL both supported, including the views; no dialect-only features outside the migration's explicit branches. |
| NFR-7 | Maintainability | `mypy --strict` and ruff clean; at least 80% coverage on new modules; functions under 50 lines. |

## 8. Interfaces and data
### 8.1 Tables (migrations 0004 to 0006)
- 0004 `run_source(run_id, source, status, pages, postings, complete, started_at, finished_at, error_type, error_message)`, primary key (`run_id`, `source`).
- 0005 `skill(skill_id, name, category, esco_uri)`; `job_skill(job_id, skill_id, evidence, source, confidence)`; `job_observation(id, run_id, job_id, source, seen_at, is_open, salary_min, salary_max, salary_currency, salary_period)`, unique (`run_id`, `job_id`); `snapshot(snapshot_id, week, run_id, built_at, params)`; `snapshot_metric(id, snapshot_id, metric, dimension, key, dimension2, key2, value, n, suppressed)`; `company(company_norm, display_name, employer_id, first_seen_at, last_seen_at)`; views `v_job_full`, `v_role_skill_salary`.
- 0006 `run_event(id, run_id, at, kind, source, stage, status, message, data)`.

### 8.2 CLI and settings
- `odyssean run [--resume RUN_ID]`, `odyssean ingest [--resume RUN_ID]`, `odyssean runs list [--limit N]`, `odyssean runs show RUN_ID`.
- `ODYSSEAN_FETCH_BATCH_SIZE` (default 100), `ODYSSEAN_RUN_LEASE_MINUTES` (30), `ODYSSEAN_LOG_FORMAT` (`json`), `ODYSSEAN_ALERT_ON_FAILURE` (false), `ODYSSEAN_HEALTHCHECK_URL` (unset), and the standard `OTEL_EXPORTER_OTLP_ENDPOINT` / `OTEL_EXPORTER_OTLP_HEADERS` / `OTEL_SERVICE_NAME` read by the OpenTelemetry SDK.

### 8.3 Stage contract change
`StageContext(run_id, now, complete)`: the `postings` mapping is removed. `NormaliseStage` reads `raw_posting` rows of the run in id order and chunks; `LifecycleStage` reads the seen source job ids of the run per source. Callers constructing `StageContext` are migrated (one test).

## 9. Edge cases and failure modes
- A source deadline cuts a fetch (SPEC-001 hotfix 7706c61): the buffered batch is flushed before the status is recorded, so nothing yielded is lost.
- Process killed between batches: committed batches stay; the source is `running` in `run_source`; resume discards its rows and re-fetches it.
- The same posting fetched twice in one run (connector yields a repeat): stored twice in `raw_posting` as today; the clean layer and `job_observation` keep one row per job (the unique key makes the second observation a no-op).
- Resume after the lease lapsed and another run started: resume is refused while the lock is held by an unexpired run.
- Resume of a run whose rows were purged by retention: nothing left to normalise for that source, so only fetched sources contribute; documented.
- `snapshot_metric` write fails after the files were published: the command fails and says so; files stay; re-running the build re-records (a new `snapshot` row).
- Alert email with the email transport unconfigured: logged as a warning with the missing setting name; the run result is unaffected.
- PostgreSQL back-fill on a large `job_enrichment`: chunked, inside the migration transaction.

## 10. Assumptions
1. One writer process at a time (the run lock); the heartbeat thread is a second connection from the same process.
2. A source is the unit of resume. A degraded source (deadline, partial) is not re-fetched on resume; a new run does that.
3. `skill_id` is derived from the canonical label (casefolded slug) because the stored enrichment does not carry the lexicon id; labels are unique in the lexicon.
4. Skill `category` is empty until the lexicon gains categories; it is a column now so analyses can fill it without a migration. Confidence is 1.0 for a curated-alias match and 0.8 for an ESCO-label match: a heuristic recorded in provenance, not a measured number (a later EXP can calibrate it).
5. Default lease of 30 minutes with a heartbeat every lease/3 is safe because the heartbeat runs on its own thread, independent of source speed.

## 11. Open questions
1. Should suppressed cells also be stored with their true counts in a private column for analysis? Decided no for now (ADR-0010): the snapshot model does not carry them and storing them widens the privacy surface.
2. Should `run --weekly` resume automatically when the previous weekly run is incomplete? Decided no (ADR-0009); revisit after the first real crash.

## 12. Rollout and rollback
Rollout: merge, run `odyssean db migrate` (the weekly image does this on start; a SQLite snapshot is taken first). The first run after the upgrade writes batches and events; nothing else changes for the snapshot output. Rollback: `alembic downgrade 0003` (tested) drops the new tables and views; the old code ignores them. Set `ODYSSEAN_ALERT_ON_FAILURE` and `ODYSSEAN_HEALTHCHECK_URL` only when ready; both default off.

## 13. Task list
| Task | Content | Requirements |
|---|---|---|
| T1 | Spec and ADRs 0009 to 0011 | all |
| T2 | `run_source` table and migration 0004; batch sink; `fetch_source` flushes; runner records sources | FR-1, FR-2, FR-6 |
| T3 | Stages read from the database; `StageContext` migration | FR-3 |
| T4 | Lease default, heartbeat thread, stale-lock tests | FR-5 |
| T5 | `--resume` | FR-4 |
| T6 | `skill`, `job_skill`, back-fill | FR-7 |
| T7 | `job_observation` | FR-8 |
| T8 | `snapshot`, `snapshot_metric` | FR-9 |
| T9 | `company` and employer link | FR-10 |
| T10 | Views, downgrade, PostgreSQL tests | FR-11, FR-12 |
| T11 | Logging setup, text format, stage binding, progress lines | FR-13 |
| T12 | `run_event` and recorder | FR-14 |
| T13 | `runs list` and `runs show` | FR-15 |
| T14 | Alert email and healthcheck ping | FR-16, FR-17 |
| T15 | OpenTelemetry extra | FR-18 |
| T16 | Redaction audit, docs, `.env.example`, CHANGELOG, THREAT_MODEL | FR-19 |

## 14. Traceability
Filled in as phases land; see the test names in each phase commit. Test modules: `tests/integration/test_incremental_persistence.py`, `test_resume.py`, `test_stale_lock.py`, `test_analytics_store.py`, `test_analytics_migration.py`, `test_run_events.py`, `test_runs_cli.py`, `tests/unit/test_observability_*.py`.
