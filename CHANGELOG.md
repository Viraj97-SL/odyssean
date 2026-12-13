# Changelog
Format: Keep a Changelog. Versioning: SemVer.

## [Unreleased]
### Added (SPEC-004: data persistence, analytics store and run observability)
- Incremental persistence: each source writes its postings in batches (`ODYSSEAN_FETCH_BATCH_SIZE`, default 100) while it fetches, tracked in a new `run_source` ledger, so a crash or a killed container loses at most one batch. `odyssean run --resume RUN_ID` and `ingest --resume` continue a failed or abandoned run without refetching finished sources. Normalise and lifecycle read from the database, so memory no longer grows with the run.
- Run lock: the lease is now 30 minutes (`ODYSSEAN_RUN_LEASE_MINUTES`) and a heartbeat thread extends it every lease/3 while the run is alive. A lapsed lock is taken over and its run marked `abandoned`; `odyssean runs unlock --force` releases one at once.
- Analytics store (migrations 0004 to 0006): `skill`, `job_skill`, `job_observation`, `snapshot`, `snapshot_metric`, `company`, `run_source`, `run_event`, and the views `v_job_full` and `v_role_skill_salary`. Skills are back-filled from existing enrichment. Every snapshot build stores its aggregates (suppressed cells keep no value or count).
- Observability: `odyssean runs list` and `runs show RUN_ID` (works while a run is going), a `run_event` timeline, INFO progress per page and batch, `ODYSSEAN_LOG_FORMAT=json|text`, an optional failure alert email (`ODYSSEAN_ALERT_ON_FAILURE`, off by default), an optional healthchecks.io-style ping (`ODYSSEAN_HEALTHCHECK_URL`) and optional OpenTelemetry spans (extra `otel`, active only when `OTEL_EXPORTER_OTLP_ENDPOINT` is set).
- `ODYSSEAN_IO_THREADS` (default 16) caps the event loop's thread pool, which carries DNS lookups and any connector that calls `asyncio.to_thread`.

### Fixed (SPEC-004)
- Logging was never configured, so every INFO line was dropped and a Railway run looked dead for 30 minutes. The CLI now calls `configure_logging` from `ODYSSEAN_LOG_LEVEL`; httpx, httpcore and ats_scrapers log WARNING and above only.
- A killed container left the run lock for 12 hours and blocked the next run. See the lock entry above.
- Circular import `pipeline.runner` -> `report` -> `cli` -> `wiring` -> `pipeline.runner`: exit codes now live in `odyssean/exit_codes.py`.

### Fixed
- A run could sit silent for hours on a slow, rate-paced source (for example SmartRecruiters fetching one page per posting at 60 requests a minute) with nothing written until every source ended. Each source now has a deadline (`ODYSSEAN_SOURCE_DEADLINE_SECONDS`, default 1800, 0 disables) that includes rate-limiter waits; a source that runs out of time keeps its postings, is reported degraded (failed if empty) with `SourceDeadlineExceeded`, and the run continues. Source start and finish are now logged.

### Added
- Project constitution (CLAUDE.md), spec/ADR/experiment templates, research reports.
- ADR-0002 (snapshot source publication policy) and ADR-0003 (ATS connector library: adopt `ats-scrapers` 0.4.0 behind our `Connector` interface, with verification evidence), both Accepted.
- PLAN-001 for SPEC-001: 83 ordered tasks with requirement IDs, tests, dependencies and parallel waves; new-dependency table, risks, rollback and threat-model impact.
- THREAT_MODEL entries T-30 (ATS library supply chain), T-31 (silver-label false confidence) and T-32 (provider terms drift).
- Python package scaffold (`src/odyssean`, uv, ruff, mypy strict, pytest with 80% coverage gate and network blocked, hypothesis profiles) [SPEC-001 T01].
- pre-commit hooks pinned to real revs (ruff, gitleaks, pre-commit-hooks) with a local `mypy --strict` hook [SPEC-001 T02].
- GitHub Actions CI: Linux/Windows/macOS matrix, ruff, mypy, pytest with coverage and diff-cover, pip-audit, a licence gate (no GPL/AGPL) and gitleaks; actions pinned by SHA with a read-only token [SPEC-001 T03].
- Settings via pydantic-settings (`ODYSSEAN_` prefix, nested `ODYSSEAN_SNAPSHOT_USE` style), secrets redacted in the effective-config renderer, `.env.example` checked against the code [SPEC-001 T04].
- Structured JSON logging with `run_id`/`source` context and redaction of emails, UK phone numbers and secrets [SPEC-001 T05].
- Provider-agnostic `LLMClient` protocol, no-op default client, and per-run call/cost caps with a deterministic-fallback signal; no cloud adapter is selectable by default [SPEC-001 T06].
- Canonical `Job` (schema v1) and loose `RawPosting` models, enums, and typed connector errors (`SourceUnavailable`, `RateLimited`, `PolicyViolation`, `ParseError`) [SPEC-001 T07].
- Snapshot small-cell suppression (n<20, complementary suppression, recorded override for lower thresholds, minimum sample for medians/percentiles) [SPEC-001 T60].
- `odyssean` CLI skeleton with every command from SPEC-001 8.3 (`--help` works for all; unimplemented commands exit 1), exit codes 0/1/2/3, `snapshot send` dry-run by default, `config show` with secrets redacted, `snapshot build --min-cell` with a recorded override below 20 [SPEC-001 T08].
- `SourcePolicy` model (tier, ToS URL and review date, rate limit, publication class, attribution) that rejects future review dates and empty attribution, plus a 92-day staleness check [SPEC-001 T10].
- Shared async HTTP client: identifying User-Agent, per-source rate limit and daily quota, retries with exponential backoff and jitter, `Retry-After`, circuit breaker; query strings are never logged [SPEC-001 T13].
- SQLite storage layer (SQLAlchemy Core): raw, clean and curated tables plus runs, rejects, employers and sponsors; timezone-aware UTC timestamps, a database-level PII-stripped check, and a test that bans SQL built from strings [SPEC-001 T16].
- Optional LLM adapters: OpenAI-compatible (any compatible endpoint, including local servers) and Gemini (extra `llm-gemini`), with typed errors, token pricing for the cost cap, and settings `ODYSSEAN_LLM_MODEL`, `_BASE_URL` and price variables; still off unless a provider, key and model are set [SPEC-001 T72].
- PII strip A: removes emails (including `[at]`/`dot` obfuscations), UK and international phone numbers, personal-profile URLs and social handles from postings before storage; deterministic, no network [SPEC-001 T21].
- Description cleaning: HTML to plain text (scripts and styles dropped, size-bounded), whitespace normalisation, configurable length cap (`ODYSSEAN_DESCRIPTION_MAX_CHARS`, default 15000) with a `truncated` flag and a SHA-256 `description_hash` [SPEC-001 T23].
- Company-name normalisation (Ltd/Limited/PLC and similar stripped, alias table), canonical URLs (https, tracking parameters and credentials removed) with de-duplication, and UTC timestamp parsing [SPEC-001 T24].
- UK-focused location parsing (city, region, country, with postcode areas and US/Canada/foreign guards such as "Cambridge, MA") and a dependency-free language detector for flagging non-English postings [SPEC-001 T25].
- Bundled ESCO and O*NET reference extracts (about 0.14 MB, CC BY 4.0) with a manifest of versions, sources, licences, attribution and checksums; `odyssean reference status` prints them, and an attribution footer helper is ready for the snapshot [SPEC-001 T41].
- Role-family classifier (ML engineer, data scientist, AI engineer, data engineer, research, MLOps, analyst, other) with an explicit `other` fallback and the winning rule reported for provenance [SPEC-001 T48].
- Seniority classifier (intern, junior, mid, senior, lead_plus, unknown) from title rules, level numerals, and description cues including years of experience [SPEC-001 T49].
- Salary extraction from structured fields then free text (ranges, k suffix, day and hour rates, up-to and from forms, bonus amounts ignored), recording currency, period and `salary_source` [SPEC-001 T50].
- Work-model derivation (remote, hybrid, onsite, unknown): structured vendor fields win over text rules, and a disagreement is kept in provenance [SPEC-001 T52].
- `features.cv_tailoring` flag: off by default, and exits 1 with "not implemented in this version" when set [SPEC-001 T09].
- `Connector` protocol, `FetchContext` and `FetchStats` for connector authors [SPEC-001 T11].
- Shared HTTP client: conditional GET cache, response size and time limits, and a per-connector host allowlist [SPEC-001 T14].
- Robots.txt is honoured for HTML/RSS sources by the shared HTTP client [SPEC-001 T15].
- `odyssean db init` and `db migrate`: Alembic baseline schema, idempotent, with a SQLite snapshot under the data directory before upgrading an existing database [SPEC-001 T17].
- Single-run lock with crash recovery and per-source status table (migration 0002) [SPEC-001 T19].
- `odyssean employers add|import|list`: employer registry with CSV import that reports duplicates and invalid rows [SPEC-001 T20].
- PII strip B: recruiter and poster names removed by contact field (`recruiter`, `contact`, `by`, ...), by pattern (contact cues, sign-offs) and wherever a name found in a field recurs; the company name is never modified. `strip_raw_posting` applies strips A and B to a whole posting [SPEC-001 T22].
- Salary normalisation to annual GBP: day, hour and month rates scale with configurable constants (`ODYSSEAN_SALARY_WORKING_DAYS_PER_YEAR`, `_HOURS_PER_DAY`), a missing currency counts as GBP for UK sources and is recorded, non-GBP pay converts only with a rate in `ODYSSEAN_SALARY_FX_TO_GBP` [SPEC-001 T51].
- Skill extraction from job text: a versioned, validated AI/ML alias lexicon (PyTorch, LangChain, LangGraph, RAG, vLLM, MLOps tools, the major clouds and more) plus ESCO knowledge skills; each skill records the matched alias and ESCO link [SPEC-001 T54].
- Golden-set format and hygiene checks for `docs/evals/`: item and manifest schemas (`silver_ai` and `synthetic_known`, provenance, labeller and adjudicator models, kappa and PABAK), a required synthetic `sanity/` subset, a frozen-file hash check, and a PII scan of every file [SPEC-001 T69].
- Connector registry with tiers (`default_on` enabled, `opt_in` needs enabling and credentials, `avoid` blocked), policy validation at registration, and a policy catalogue with policy-only entries for LinkedIn, Indeed, Jooble and Careerjet that cannot be registered or enabled [SPEC-001 T12].
- Normaliser: every posting is PII-stripped first, then cleaned, parsed and validated against the `Job` schema; invalid postings go to the reject table with one reason per defect and never reach the clean layer; detected language is kept in provenance [SPEC-001 T26].
- ATS adapter base on `ats-scrapers` 0.4.0 (base install only): its requests go through our shared HTTP client (User-Agent, rate limit, caching, size limits, declared hosts), proxy environment variables are ignored, failures become typed errors (`BoardNotFound` added), and CI fails if `cloakbrowser` or `httpcloak` appear [SPEC-001 T29].
- PostgreSQL support through the `postgres` extra (`pg8000`): `postgres://` and `postgresql://` URLs just work, a missing driver gives an actionable error, and the storage test suite runs on SQLite and PostgreSQL (CI service container) [SPEC-001 T18].
- Home Office sponsor register loader: finds the current CSV on the gov.uk page, refreshes at most weekly, and keeps the previous table if the page or file layout changes [SPEC-001 T36].
- Hacker News "Who is hiring?" connector (default on, non-commercial publication class): UK top-level comments from the latest thread, poster handle, emails and contact names removed before anything is stored [SPEC-001 T37].
- DWP Work Hub connector (default on; low rate, personal use, non-commercial publication class, DWP attribution). Its page selectors are unverified because the live site refused our client [SPEC-001 T38].
- Bundled starter list of 47 UK/London AI/ML and tech employers with public ATS boards (company and board slug only), with provenance and verification notes; `odyssean employers seed` imports it. yc-oss and Tech Nation are listed as opt-in external seeds, off by default [SPEC-001 T39].
- ONS vacancy series (AP2Y, UK vacancies in thousands) fetched at most weekly and cached with OGL attribution; `odyssean reference status` shows its release and attribution once fetched [SPEC-001 T42].
- Synthetic sanity subsets for the attributes, skills and dedup stages, generated from structured specs with ground truth known by construction, plus a drift check [SPEC-001 T70].
- Cohen's kappa and PABAK for labeller agreement, and a golden-set manifest writer that records model ids, prompt hashes, kappa, PABAK and the file hash and refuses to rewrite a frozen set [SPEC-001 T71].
- Async pipeline runner: per-source fan-out with failure isolation, bounded concurrency, one transaction per stage, and run-lock heartbeat [SPEC-001 T27].
- Run report (JSON stored on the run, plus a human summary that lists failed, degraded and skipped sources first) and a configurable exit-code policy [SPEC-001 T28].
- Greenhouse public job boards are fetched by a default-on connector (structured workplace type from the board's "Location Type" metadata) [SPEC-001 T30].
- Lever public job boards are fetched by a default-on connector that keeps `salaryRange` and `workplaceType` as structured values [SPEC-001 T31].
- Ashby public job boards are fetched by a default-on connector that keeps compensation, `isRemote` and `workplaceType` as structured values [SPEC-001 T32].
- Added a default-on SmartRecruiters connector (public postings API, listing plus detail) [SPEC-001 T33].
- Added a default-on Workable connector (public careers-widget endpoint) [SPEC-001 T34].
- Added a default-on Personio connector that reads the public XML feed in English [SPEC-001 T35].
- Added opt-in Adzuna and Reed connectors (your own keys via `ODYSSEAN_SOURCES_*`; skipped without keys; `aggregate_noncommercial` with attribution), querying all AI/ML role families [SPEC-001 T40].
- Repeat sightings of a posting now update `last_seen_at` instead of being ignored; exact dedup key (company, title, location) added [SPEC-001 T43].
- Fuzzy duplicate detection (MinHash LSH, company plus the first 200 description characters, title excluded); parameters are `ODYSSEAN_DEDUP_NUM_PERM`, `_SHINGLE_SIZE`, `_THRESHOLD`, `_DESCRIPTION_PREFIX_CHARS` [SPEC-001 T44].
- `odyssean dedup explain <job_id>` shows the merge rule, similarity and cluster members; every merge is recorded in the new `dedup_merge` table (migration 0003); dedup can be re-run from the clean layer offline (`odyssean.dedup.audit.run_dedup`) [SPEC-001 T45].
- Recruitment agencies are recognised from a built-in alias list (`odyssean.dedup.agency.is_agency`); agency postings are never merged with another company's [SPEC-001 T46].

- Lifecycle: jobs missing from a complete fetch of their source get `closed_at`; partial or failed fetches close nothing, a drop of more than 50% waits for a second confirmed miss, and a closed job that reappears is reopened [SPEC-001 T47].
- Employers are joined to the Home Office sponsor register by company name (exact, then fuzzy at a score of 92 or more), with the match method and score recorded; text sponsorship signals ("no visa sponsorship", "British citizens only") are read separately [SPEC-001 T53].
- Jobs are enriched into the curated layer (role family, seniority, work model, annual GBP pay, skills, sponsor join, agency flag) with an `enrichment_version` and a provenance entry per field [SPEC-001 T55].
- `process --from raw|clean` rebuilds the clean and curated layers offline and identically; the runner refreshes the sponsor register and the ONS series when those sources are enabled [SPEC-001 T56].
- A fixture-backed end-to-end test runs the whole pipeline on SQLite with no keys and asserts zero LLM calls (G1 acceptance in CI) [SPEC-001 T58].
- Weekly snapshot data model and aggregates: role family, seniority, work model, London vs rest of UK, top and rising/cooling skills, salary percentiles, sponsorship share and top hiring companies, with Wilson and bootstrap intervals, a fixed-source-weight index and Mann-Kendall trend tests [SPEC-001 T59].
- Snapshot publication gate: sources are used only when `publication` and `snapshot.use` allow it (unset fails closed), an overdue terms review blocks a source, and a manifest records `use`, per-source row counts with exclusion reasons, parameters, code version and a content hash [SPEC-001 T61].
- Snapshot notes: attribution of every contributing source (and the sponsor register when sponsor figures are shown), a non-commercial statement when a non-commercial source is used, and a methodology note with source mix, date range, de-duplication and suppression rules [SPEC-001 T62].
- Weekly snapshot shows each source's count, mix share, salary and weekly volume next to the combined figures, so source bias is visible [SPEC-001 T63].
- Weekly snapshot charts: PNGs at 1080x1350 (carousel) and 1200x627 (link share) for the headline figures, role family, top skills, pay, seniority, work model, location, skills on the move and weekly volume by source, with labelled axes, n, source attribution and the Westwatch brand line [SPEC-001 T64].
- Weekly snapshot email (HTML and plain text, autoescaped) and a LinkedIn post text under a configured character limit, both carrying the methodology, the non-commercial statement and the source attribution; the email is returned with the PNG charts attached [SPEC-001 T65].
- Snapshot validation gate: before any output is written the build checks for NaN or infinity, overlapping chart labels, empty chart cards, a weekly salary median far from the rolling median, and personal data in the rendered text; any failure names the check and exits 3 with no files left behind [SPEC-001 T66].
- Email delivery (`odyssean.delivery`): SMTP (STARTTLS or SSL) and Resend transports behind one send function; dry-run by default, recipients masked in logs and results, PNG attachments only, and a send result for the run report [SPEC-001 T67].
- `odyssean snapshot build` writes the weekly snapshot (HTML and text email, LinkedIn text, chart PNGs at two sizes, manifest) to `<data_dir>/snapshots/<week>/`; `snapshot send` is a dry run unless `--confirm`; `run --weekly` runs the pipeline and then builds the snapshot. A forced ineligible source, a failed validation check or a week under `ODYSSEAN_SNAPSHOT_MIN_TOTAL` (default 200) exits 3 and writes nothing [SPEC-001 T68].
- Labelling tool (`odyssean.metrics.labelling`): two independent LLM labellers, a third-model adjudicator on disagreement or low confidence, schema-validated answers, budget caps, resumable cached runs, and an agreement report (kappa, PABAK) [SPEC-001 T73].
- Baseline metrics harness (`odyssean.metrics.baseline`): the 12 FR-34 metrics for stages 1 to 6, deterministic for a seed, scored on the sanity subsets and any intact frozen silver set [SPEC-001 T74].
- `odyssean metrics baseline [--golden DIR] [--seed N] [--out DIR] [--sanity-answers FILE]` writes `baseline.json` and `baseline.md` with pinned inputs, kappa and PABAK from frozen manifests, and per-labeller sanity accuracy [SPEC-001 T75].
- Silver-label runner `python -m odyssean.metrics.silver_run` (gemini-2.5-flash and gemma-3-27b-it, adjudicated by gemini-2.5-pro, spend-capped). No golden set is frozen yet: blocked on a working Gemini API key [SPEC-001 T76].
- EXP-001 baseline write-up (`docs/experiments/EXP-001-baseline.md`) on the synthetic sanity subsets only; status Running until the silver sets are frozen [SPEC-001 T77].
- Docker image for the weekly job (slim, uv-built, non-root uid 10001), `docker-compose.example.yml` for self-hosters, and the `odyssean-weekly` entry point, which adds `--confirm` only when `ODYSSEAN_WEEKLY_SEND=true`; exit-code contract in `docs/runbooks/weekly-run.md` [SPEC-001 T78].
- `perf` pytest marker (excluded from the default run) and `odyssean.metrics.perf`: NFR-1 reprocess timing and query p95 on a synthetic 100k-job load [SPEC-001 T79].
### Changed
- DWP Work Hub connector is now opt-in instead of default on: its identifying User-Agent received HTTP 403, and clients are not disguised. Re-enable as default once access and selectors are verified [SPEC-001 T38].
- Maintainer decisions of 2026-12-12 applied across the docs: the weekly snapshot is declared non-commercial and uses all sources in aggregate only with per-source attribution (`publication` field replaces `publishable_in_aggregate`; `snapshot.use: noncommercial` gate); CV processing is local by default with redacted-only, explicitly opted-in cloud LLM use; golden sets are "silver (AI-labelled)" by two LLMs plus a third adjudicator, with a synthetic sanity subset and no human adjudication.
- ADR-0001 is Accepted; SPEC-001 is Approved; R-00 open questions 1-8 are answered or deferred (legal review before M7).
- `sources list|enable|disable|check`, `ingest`, `process`, `run` and `report last` now work (previously stubs); enable/disable persists in `<data_dir>/sources.json`; `ingest` and `run` accept `--source`, `--dry-run`, `--fail-on-degraded` and `--fail-on-source-failure` [SPEC-001 T57].
- Snapshot charts fill the plot area for any category count (no empty band under portrait charts) [SPEC-001 T64b].
- Docs: README setup and usage rewritten around real commands, with the sample snapshot images; runbooks for the quarterly terms review (`docs/runbooks/tos-review.md`) and the weekly run (`docs/runbooks/weekly-run.md`) [SPEC-001 T80].
- Renamed the project to Odyssean (package, CLI, `ODYSSEAN_` env prefix) and the weekly snapshot to Westwatch; `ATALANTA_*` variables are no longer read.
### Fixed
- An ATS fetch whose per-posting detail requests failed is now reported as degraded with a count, instead of looking complete; nothing is closed on that source [SPEC-001 T47 follow-up].
### Security
### Removed
