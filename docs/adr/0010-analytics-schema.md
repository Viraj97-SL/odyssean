# ADR-0010: Normalised analytics tables beside the three data layers
- Status: Accepted
- Date: 2026-12-13
- Deciders: Repo maintainer (requested 2026-12-13)
- Related: SPEC-004 (FR-7 to FR-12); ADR-0008

## Context
Skills are a JSON column, salary is only as first seen, repeat sightings only move `last_seen_at`, weekly aggregates exist only as published files, and the company link (`job.employer_id`) is never filled. Analysis over time needs real tables.

## Options considered
### Option A: query the JSON and rebuild aggregates on demand
Pros: no schema change. Cons: JSON queries differ between SQLite and PostgreSQL; history of salary and weekly figures cannot be recovered.
### Option B: a separate warehouse (DuckDB, ClickHouse)
Pros: analytics-grade. Cons: a new dependency and a sync job for a one-maintainer toolkit.
### Option C: normalised tables and views in the same database (chosen)
Pros: portable SQL, no new service, built in the same transaction as the data. Cons: more tables to keep in step.

## Decision
We choose Option C.
- `skill` + `job_skill` are written by the enrichment stage from the extracted skills; `job_enrichment.skills` stays for compatibility (the snapshot reads it). Skill ids are casefolded slugs of the canonical label.
- `job_observation` gets one row per (run, job) where the job was seen, with the salary as posted then, and an `is_open = false` row when a run closes a job. It is built by the normalise and lifecycle stages from data they already hold.
- `snapshot` + `snapshot_metric` are written from `SnapshotData` after publication. A suppressed cell is stored with `suppressed = true` and NULL value and n: the model never holds the hidden number, and storing it would widen the privacy surface for no published benefit.
- `company` is keyed by `company_norm`; employer links come from matching the normalised employer name. No foreign key from `job`, because the clean layer is rebuildable and `company` must survive a rebuild.
- Views `v_job_full` and `v_role_skill_salary` use only portable SQL, with one dialect branch for string aggregation (`group_concat` on SQLite, `string_agg` on PostgreSQL).

## Consequences
- Positive: SQL-queryable history for every dimension; same code path on both databases; no new service.
- Negative / accepted trade-offs: duplicated skill data (JSON and rows); confidence values are heuristic until measured; categories are empty until the lexicon has them; views are not tracked by Alembic autogenerate (the migration test covers them).
- Follow-ups and revisit trigger: an EXP to calibrate skill confidence; lexicon categories; if analysis outgrows SQL, export to Parquet rather than adding a server.
