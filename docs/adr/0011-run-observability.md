# ADR-0011: Structured logs, a database event table, optional OTLP and a healthcheck ping
- Status: Accepted
- Date: 2026-12-13
- Deciders: Repo maintainer (requested 2026-12-13)
- Related: SPEC-004 (FR-13 to FR-19); SPEC-001 NFR-4

## Context
The weekly run is deterministic Python with no LLM call. Its failure modes are slow or stuck sources, partial data and a dead process. The maintainer must see progress, read a timeline afterwards, and be told about a failed run unattended. The project is self-hosted and open source: observability must cost nothing and need no account by default.

## Options considered
### Option A: LangSmith or Langfuse
Pros: good LLM traces. Cons: built for LLM calls, which the weekly run has none of; hosted accounts and keys; a dependency for a feature set that does not apply.
### Option B: Prometheus or a metrics server
Pros: standard. Cons: a run-to-completion job has nothing to scrape.
### Option C: structured logs + `run_event` table + optional OpenTelemetry OTLP export + optional healthcheck ping + optional failure email (chosen)
Pros: logs work on every platform's log viewer; the table gives history queryable by the CLI and survives log retention; OTLP plugs into any backend (Grafana, Honeycomb, Jaeger) when wanted; a healthcheck catches the case where the job never starts or dies silently, which no in-process signal can. Cons: five small mechanisms instead of one.

## Decision
We choose Option C. LangSmith/Langfuse tracing stays an optional later addition for the LLM-gated client only and is not built now.
- The CLI configures logging (it was never called before). JSON by default, `text` for terminals. `run_id`, `source` and `stage` are bound with context variables; the runner logs progress per batch.
- `run_event` rows record the run, source and stage lifecycle. Writing them can fail without failing the run.
- OpenTelemetry is the `otel` extra. Without the extra or `OTEL_EXPORTER_OTLP_ENDPOINT` the tracer is a no-op and nothing is imported.
- `ODYSSEAN_HEALTHCHECK_URL` pings start, success and fail. `ODYSSEAN_ALERT_ON_FAILURE` sends an email through the existing delivery settings. Both default off.
- Nothing carries secrets, URLs or posting text; the existing redacting filter is applied and event and alert text is built from error types and counts only.

## Consequences
- Positive: visible progress, a durable timeline, unattended alerting, and a path to any trace backend, with no cost by default.
- Negative / accepted trade-offs: observability code sits in the run path (guarded so it cannot fail the run); the database is also a log store (small rows, per run).
- Follow-ups and revisit trigger: LLM-client tracing when SPEC-002 makes LLM calls routine; retention for `run_event` if it grows.

## Addendum: blocking work

Connectors reached through `ats-scrapers` run `afetch()` on our loop, but the library calls `asyncio.to_thread` for its httpcloak paths. `asyncio.timeout` cannot interrupt a thread, so the per-source deadline stops waiting while the thread ends on its client's socket timeout. The runner installs a capped default executor (`ODYSSEAN_IO_THREADS`, 16) so the process thread count stays bounded.
