# ADR-0009: Persist postings per batch and resume by source
- Status: Accepted
- Date: 2026-12-13
- Deciders: Repo maintainer (requested 2026-12-13)
- Related: SPEC-004 (FR-1 to FR-6); SPEC-001 NFR-3

## Context
`run_pipeline` collected every posting of every source in a list and wrote nothing until all sources had ended. A 45-minute weekly run on Railway was silent and a late crash would have lost everything. The run lock lease was 12 hours, so a killed run would also have blocked a retry for half a day.

## Options considered
### Option A: keep memory collection, add logging only
Pros: no change to the data flow. Cons: does not fix loss on crash or memory growth.
### Option B: write clean-layer jobs as each batch arrives (normalise inside the fetch)
Pros: jobs appear immediately. Cons: dedup, lifecycle and enrichment still need the whole run, so partial jobs would be visible in a half-run; resume must reason about job rows.
### Option C: write PII-stripped `raw_posting` rows per batch; stages read them back from the database (chosen)
Pros: the raw layer is already the rebuildable base of the other layers (FR-28), so a resume only has to re-run idempotent stages; memory is bounded by the batch; the PII strip stays before the first write. Cons: the raw table grows during the run, and normalisation reads each posting once more (a bounded cost).

Resume trigger: **A** automatic resume of the last incomplete run, or **B** an explicit `--resume <run_id>` (chosen). Automatic resume can silently continue a run the maintainer meant to abandon, and mixes weeks if a run was left over; an explicit id is auditable and costs one flag.

## Decision
We choose Option C with an explicit `--resume`.
1. A sink strips PII and inserts a batch (at most `fetch_batch_size`, flushed at page boundaries too) into `raw_posting` in its own transaction, then updates the source's row in `run_source`.
2. The source is the unit of resume: `ok`, `degraded` and `skipped` sources are kept; `pending`, `running` and `failed` sources have their rows for that run deleted and are fetched again. All stages run again; they are idempotent.
3. The lease default drops to 30 minutes. A background heartbeat thread extends it every lease/3 for the life of the run, so a long source never lapses the lease, and a dead process blocks the next run for at most 30 minutes.
4. `StageContext` no longer carries postings.

## Consequences
- Positive: a crash loses at most one batch; progress is visible in the database; memory is flat; a retry is not blocked for hours.
- Negative / accepted trade-offs: `StageContext` changed (one test migrated); a degraded source is not retried by resume; the heartbeat adds a second connection and a small write every ten minutes; SQLite writers can briefly contend (default busy timeout applies).
- Follow-ups and revisit trigger: resume from the middle of a source needs a connector-level cursor; revisit if a single source regularly exceeds the deadline.
