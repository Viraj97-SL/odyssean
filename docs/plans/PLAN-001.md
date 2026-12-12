# PLAN-001: Core job-intelligence engine and weekly market snapshot
| Field | Value |
|---|---|
| Status | Draft, awaiting maintainer approval [STOP] (CLAUDE.md PLAN gate) |
| Spec | SPEC-001 (Approved 2026-12-12) |
| ADRs | ADR-0001 (Accepted), ADR-0002 (snapshot source publication policy, Accepted), ADR-0003 (ATS connector library, Accepted) |
| Experiments | EXP-001 baseline (T77), EXP-016 labelling agreement (T73, T76); EXP-002, EXP-003, EXP-004, EXP-005 are prepared for, not run, here |
| Owner / Created | Repo maintainer / 2026-12-12 |
| Tasks | 83 |

## 1. Scope
Implements SPEC-001 FR-1..FR-47 and NFR-1..NFR-8 for ROADMAP M0, M2, M3, M4 and the baseline part of M1: canonical schema, connector framework with source policy, default-on connectors, PII strip, normalise, dedup port, enrichment baseline, storage, CLI, snapshot v2, baseline metrics harness, and the shadow-then-cutover path off the old Railway job. Out of scope: SPEC-002 (CV, matching), SPEC-003 (assisted apply), CV tailoring, pgvector.

No application code is written by this document. Implementation follows CLAUDE.md: one task at a time, failing test first, minimum code, then refactor; VERIFY output pasted per task.

## 2. Affected modules (new `src` layout)
The package name is not final (SPEC-001 open question 6). `atalanta` is a placeholder; a rename is a mechanical task (package directory, `pyproject` name and script, imports, Docker image, docs), done once before the first public push and not scheduled here.

```
src/atalanta/
  config/        settings.py, logging.py                      (T04, T05)
  llm/           protocol.py, null.py, accounting.py, adapters/ (T06, T72)
  domain/        raw.py, job.py, policy.py, errors.py          (T07, T10)
  connectors/    base.py, registry.py, http/ (client, ratelimit, cache, robots)   (T11-T15)
    ats/         bridge.py, greenhouse.py, lever.py, ashby.py, smartrecruiters.py,
                 workable.py, personio.py                     (T29-T35)
    sponsor_register.py, hn.py, dwp.py, adzuna.py, reed.py   (T36-T38, T40)
  reference/     esco.py, onet.py, ons.py (+ bundled data)    (T41, T42)
  storage/       tables.py, engine.py, repos.py, migrations/  (T16-T20)
  pii/           strip.py, names.py, posting.py               (T21, T22)
  normalise/     text.py, company.py, location.py, pipeline.py (T23-T26)
  dedup/         exact.py, fuzzy.py, audit.py, lifecycle.py   (T43-T47)
  enrich/        role_family.py, seniority.py, salary.py, work_model.py,
                 sponsorship.py, skills.py, provenance.py     (T48-T55)
  pipeline/      stage.py, runner.py, report.py               (T27, T28, T56)
  snapshot/      aggregates.py, suppression.py, policy_gate.py, manifest.py,
                 charts.py, render.py, validate.py, send.py   (T59-T68)
  metrics/       harness.py, labelling.py, agreement.py, sanity.py (T69-T75)
  cli/           app.py + one module per command group        (T08, T57, T68, T75)
tests/{unit,integration,eval,e2e}/ ; tests/fixtures/<source>/ ; docs/evals/<stage>/
Dockerfile, .github/workflows/ci.yml, .env.example, pyproject.toml, uv.lock
```
Not carried over from v0.x: LangGraph agents, Tailor, Matchmaker, ChromaDB, `scripts/`, any CV, skill-inventory or project-bank data (Assumption 9 and 8 of SPEC-001). Logic is ported by reading, with fresh tests and fixtures.

## 3. Data and API changes
- **Tables (SQLAlchemy Core, Alembic migrations):** `raw_posting` (PII-stripped payload JSON, fetch id, retention date), `job` (clean, canonical schema v1), `job_enrichment` (curated, versioned with provenance), `reject`, `run`, `source_status`, `employer`, `sponsor`, `dedup_merge`, `snapshot_manifest`. Each layer is rebuildable from the one below (FR-28).
- **Configuration (env, `ATALANTA_` prefix, all in `.env.example`):** `DATABASE_URL`, `DATA_DIR`, `RAW_RETENTION_DAYS` (90), `SNAPSHOT_USE` (unset by default; `noncommercial` to include `aggregate_noncommercial` sources), `SNAPSHOT_MIN_CELL` (20), `SNAPSHOT_MIN_TOTAL` (200), `LLM_MAX_CALLS_PER_RUN`, `LLM_MAX_COST_USD_PER_RUN` (1.00), `FEATURES_CV_TAILORING` (false), per-connector keys (Adzuna, Reed) and SMTP/Resend settings.
- **Public interfaces:** `Connector` protocol and `SourcePolicy` (SPEC-001 8.2, with the `publication` field from ADR-0002), the CLI in 8.3, the run report JSON, the snapshot manifest JSON, the golden-set file format (silver plus sanity subsets).
- **Breaking vs the old repo:** none; the old repo and its Railway DB are untouched. History is not imported by default (SPEC-001 question 4).

## 4. Tasks
Each task is intended to take under half a working day, is done test-first, and ends with lint, mypy, tests and security output pasted. Sizes are my estimates; split any task that grows beyond half a day rather than stretching it. `Reqs` are SPEC-001 IDs (T-nn are threat IDs). Calendar-bound tasks (T82, T83) are short in effort but span weeks.

| ID | Workstream | Task | Reqs | First tests (RED) | Depends on |
|---|---|---|---|---|---|
| T01 | M0 Foundation | Scaffold package and tool config: `pyproject.toml` (uv, hatchling, Python 3.12, extras `postgres`, `llm-gemini`, `llm-openai`), `src/atalanta/` with `py.typed`, ruff, mypy strict, pytest with 80% coverage gate, pytest-socket (no network), hypothesis profile | NFR-6, NFR-7 | tests/unit/test_package_layout.py::test_single_import_root (LEARNINGS dual-import gotcha); `uv sync && uv run pytest -q --cov` passes on an empty suite | - |
| T02 | M0 Foundation | pre-commit: run `pre-commit autoupdate` (replace placeholder revs), hooks for ruff, ruff-format, mypy, gitleaks, detect-private-key, large files | NFR-2, NFR-7 | tests/unit/test_precommit_config.py::test_no_placeholder_revs; `pre-commit run --all-files` output pasted | T01 |
| T03 | M0 Foundation | GitHub Actions CI: matrix Linux/Windows/macOS on Python 3.12; ruff, format check, mypy, pytest with coverage and diff-cover (90% changed lines), pip-audit, gitleaks, licence gate (no GPL/AGPL), base-install-only job; actions pinned by SHA; minimal token permissions | NFR-2, NFR-6, NFR-7; T-08, T-29 | tests/unit/test_licence_gate.py::test_flags_gpl_and_allows_lgpl_dev; actionlint clean; CI green on a branch | T01 |
| T04 | M0 Foundation | Settings via pydantic-settings (SecretStr, nested, `ATALANTA_` prefix), `.env.example`, redacting `config show` helper | FR-46 | tests/unit/test_settings.py::test_redaction; ::test_env_example_complete (AC-46) | T01 |
| T05 | M0 Foundation | Structured JSON logging with `run_id`/`source` context variables and a redaction filter (secrets, emails, phones) | NFR-4; T-15 | tests/unit/test_logging.py::test_no_pii_or_secrets_in_logs | T01 |
| T06 | M0 Foundation | `LLMClient` protocol, `NullLLM` default, token and cost accounting, hard per-run caps with deterministic fallback signal | FR-47, NFR-5 | tests/unit/test_llm_protocol.py::test_noop_and_cost_cap (AC-47); ::test_no_cloud_adapter_default | T01 |
| T07 | M0 Foundation | Domain models: `RawPosting`, canonical `Job` v1 (section 8.1), enums, typed errors (`SourceUnavailable`, `RateLimited`, `PolicyViolation`, `ParseError`) | FR-1, FR-3 | tests/unit/test_job_schema.py (AC-1 base cases); tests/unit/connectors/test_errors.py::test_error_hierarchy | T01 |
| T08 | M0 Foundation | Typer CLI skeleton: every command in section 8.3 present with `--help`, exit codes 0/1/2/3, dry-run defaults for send and write-outside-data-dir commands | FR-32 | tests/unit/test_cli.py::test_help_all_commands; ::test_send_defaults_to_dry_run (AC-32) | T04 |
| T09 | M0 Foundation | Feature flag `features.cv_tailoring` (default false): no tailoring import, no CV read; true exits with "not implemented in this version" | FR-36 | tests/unit/test_feature_flags.py::test_tailoring_not_imported_by_default (AC-36) | T04, T08 |
| T10 | Connector framework | `SourcePolicy`, `Publication` (`aggregate_ok`/`aggregate_noncommercial`/`never`), `RateLimit`; validation (future review date, empty attribution unless `never`); staleness helper (92 days) | FR-4, NFR-8 | tests/unit/test_source_policy.py::test_registration_requires_valid_policy (AC-4); ::test_stale_tos_review_warns | T07 |
| T11 | Connector framework | `Connector` protocol, `FetchContext`, `FetchStats`, run-id plumbing | FR-3 | tests/unit/connectors/test_protocol.py::test_fake_connector_yields_rawpostings | T07, T10 |
| T12 | Connector framework | Connector registry, tiers, policy catalogue incl. policy-only `avoid` entries (LinkedIn, Indeed, Jooble, Careerjet); refuse to register or enable `avoid` | FR-5 | tests/unit/test_registry.py::test_avoid_tier_cannot_be_enabled (AC-5) | T10, T11 |
| T13 | Connector framework | Shared HTTP client A: identifying User-Agent, per-connector rate limiter, retry with exponential backoff and jitter, `Retry-After`, circuit breaker | FR-14, NFR-3 | tests/unit/test_http_client.py::test_retry_after_and_rate_limit (AC-14); ::test_circuit_breaker | T05, T07 |
| T14 | Connector framework | HTTP client B: conditional requests (ETag/If-Modified-Since) cache, response size and time limits, declared-host allowlist per connector | FR-14; T-07, T-25 | tests/unit/test_http_client.py::test_conditional_get; ::test_size_limit; ::test_undeclared_host_blocked | T13 |
| T15 | Connector framework | HTTP client C: robots.txt check for non-API (HTML/RSS) sources, `PolicyViolation` on disallow | FR-14 | tests/unit/test_http_client.py::test_robots_disallow (AC-14) | T13 |
| T16 | Storage | Storage: SQLAlchemy 2 Core tables for raw, clean, curated, rejects, runs, employers, sponsors; engine factory for SQLite; parameterised queries only | FR-28, FR-29 | tests/integration/test_layers.py (table creation, rebuild skeleton); tests/unit/test_no_raw_sql_concat.py | T04, T07 |
| T17 | Storage | Alembic baseline migration; `db init` / `db migrate` (idempotent); pre-migrate DB snapshot helper | FR-29 | tests/integration/test_migrations.py::test_empty_db_and_rerun_noop (AC-29) | T16, T08 |
| T18 | Storage | PostgreSQL backend via `pg8000` extra; CI Postgres service container; whole storage suite runs on SQLite and Postgres | FR-29; NFR-6 | tests/integration/test_storage_backends.py (SQLite and `postgres` marker) (AC-29) | T17, T03 |
| T19 | Storage | Run lock and run-state repository (one run at a time; crash leaves DB consistent) | NFR-3 | tests/integration/test_run_lock.py::test_second_run_refused; ::test_crash_rolls_back | T16 |
| T20 | Storage | Employer registry: model, add/import CSV/list CLI, duplicate-slug report, `active` filter | FR-8 | tests/unit/test_employers.py::test_import_dedups_and_active_filter (AC-8) | T16, T08 |
| T21 | PII and normalise | PII strip A: emails (incl. obfuscated), UK phone formats, personal-profile URLs, social handles; deterministic, no network | FR-15 | tests/unit/test_pii_strip.py::test_synthetic_corpus_100pct (AC-15), hypothesis property tests | T07 |
| T22 | PII and normalise | PII strip B: recruiter/poster names by field and pattern; never touches `company_name`; no-network assertion; integration no-PII-in-storage test | FR-15, NFR-2; T-17 | tests/unit/test_pii_strip.py::test_company_name_untouched; tests/integration/test_no_pii_in_storage.py | T21, T16 |
| T23 | PII and normalise | Normalise A: HTML to plain text (size-bounded), length cap with `truncated`, `description_hash` | FR-16 | tests/unit/test_normalise.py::test_html_cap_and_company_norm (AC-16, part 1) | T07 |
| T24 | PII and normalise | Normalise B: company normalisation with alias table (Ltd/Limited/PLC), canonical URLs, UTC timestamps | FR-16 | tests/unit/test_normalise.py::test_company_norm_variants (AC-16, part 2) | T07 |
| T25 | PII and normalise | Normalise C: UK-focused location parser (raw string kept), detected-language field for non-English postings | FR-16 | tests/unit/test_normalise.py::test_location_parsing; ::test_language_flag | T07 |
| T26 | PII and normalise | Normaliser orchestrator: schema validation, rejects table with reasons, PII strip before first write | FR-1, FR-2, FR-15 | tests/unit/test_normalise.py::test_invalid_records_go_to_rejects (AC-2); AC-1 per-connector fixtures | T21, T22, T23, T24, T25, T16 |
| T27 | Runner and report | Pipeline `Stage` protocol and async runner: per-source fan-out and failure isolation, semaphores, transaction per stage | NFR-3; ADR-0001 D2 | tests/integration/test_failure_isolation.py::test_one_source_down; tests/unit/test_runner.py | T11, T13, T19, T26 |
| T28 | Runner and report | Run report (JSON plus human summary): per-source ok/degraded/failed/skipped with reason, counts per stage, LLM calls and cost, policy warnings; exit-code policy | FR-33, NFR-4 | tests/integration/test_run_report.py (AC-33) | T27 |
| T29 | Connectors and reference data | ATS adapter base: pinned `ats-scrapers==0.4.0` (base install only), `proxy=""` plus transport bridge to the shared client, error mapping to typed errors, empty-board sanity check, CI extras guard | FR-3, FR-14; ADR-0003; T-30 | tests/unit/connectors/test_ats_bridge.py::test_requests_use_shared_client; ::test_no_stealth_extras_installed; ::test_env_proxy_ignored | T11, T14, T03 |
| T30 | Connectors and reference data | Greenhouse connector and sanitised fixtures (pagination, content) | FR-6 | tests/unit/connectors/test_greenhouse.py (AC-6) | T29 |
| T31 | Connectors and reference data | Lever connector and fixtures (structured `workplaceType`, salary) | FR-6 | tests/unit/connectors/test_lever.py (AC-6) | T29 |
| T32 | Connectors and reference data | Ashby connector and fixtures (compensation, `isRemote`/`workplaceType`) | FR-6 | tests/unit/connectors/test_ashby.py (AC-6) | T29 |
| T33 | Connectors and reference data | SmartRecruiters connector and fixtures (first-party if the library fails the fixtures) | FR-7 | tests/unit/connectors/test_smartrecruiters.py (AC-7) | T29 |
| T34 | Connectors and reference data | Workable connector and fixtures | FR-7 | tests/unit/connectors/test_workable.py (AC-7) | T29 |
| T35 | Connectors and reference data | Personio connector and fixtures (XML feed, German default language) | FR-7 | tests/unit/connectors/test_personio.py (AC-7) | T29 |
| T36 | Connectors and reference data | Home Office sponsor register connector: CSV link discovery, cache window, keep previous table on `ParseError` | FR-9 | tests/unit/connectors/test_sponsor_register.py::test_cache_and_layout_change (AC-9) | T11, T14, T16 |
| T37 | Connectors and reference data | HN "Who is hiring" connector with PII strip applied before storage | FR-10 | tests/unit/connectors/test_hn.py::test_emails_and_handles_stripped (AC-10) | T11, T22 |
| T38 | Connectors and reference data | DWP Work Hub connector (low rate, `aggregate_noncommercial`, personal-use flag, robots check) | FR-11 | tests/unit/connectors/test_dwp.py::test_rate_and_publication_policy (AC-11) | T11, T15 |
| T39 | Connectors and reference data | Employer seed list: public ATS slugs only with provenance README; opt-in external seed import (yc-oss, Tech Nation) off by default with licence notes | FR-8; R-00 Q8 | tests/unit/test_employers.py::test_seed_has_no_personal_data; ::test_external_seeds_off_by_default | T20 |
| T40 | Connectors and reference data | Opt-in Adzuna and Reed connectors (port; skipped without key; `aggregate_noncommercial`) | FR-13 | tests/unit/connectors/test_adzuna_reed.py::test_skipped_without_key (AC-13) | T12, T14 |
| T41 | Connectors and reference data | Reference data: bundled ESCO and O*NET extracts with licence and attribution strings, loader, `reference status` | FR-12 | tests/unit/test_reference_data.py::test_attribution_present (AC-12) | T04 |
| T42 | Connectors and reference data | ONS vacancy series fetch and cache with attribution | FR-12 | tests/unit/test_reference_data.py::test_ons_cached_and_attributed | T14, T41 |
| T43 | Dedup | Exact dedup (stable key and `(source, source_job_id)`); repeat sighting updates `last_seen_at` | FR-17 | tests/integration/test_dedup_exact.py::test_repeat_sighting_updates_last_seen (AC-17) | T26, T16 |
| T44 | Dedup | Fuzzy dedup: MinHash LSH port with `datasketch`, parameters from config (128 perms, 4-word shingles, 0.85, title excluded) | FR-18 | tests/unit/test_dedup_fuzzy.py::test_reworded_title_clusters; ::test_different_body_not_clustered (AC-18) | T43 |
| T45 | Dedup | Merge audit trail, `dedup explain`, re-run from clean without network | FR-19 | tests/integration/test_dedup_explain.py (AC-19) | T44 |
| T46 | Dedup | Agency flag from alias list (no cross-company merge) | FR-20 | tests/unit/test_agency_flag.py (AC-20) | T43 |
| T47 | Dedup | Lifecycle: `closed_at` on complete fetches only; partial fetch and more than 50% drop guarded | FR-31 | tests/integration/test_lifecycle.py::test_partial_fetch_does_not_close (AC-31) | T43, T27 |
| T48 | Enrichment | Role-family rule classifier (port) with `other` fallback | FR-21 | tests/unit/enrich/test_role_family.py (AC-21) | T07 |
| T49 | Enrichment | Seniority rules (port) | FR-22 | tests/unit/enrich/test_seniority.py (AC-22) | T07 |
| T50 | Enrichment | Salary extraction: structured fields first, text patterns second, originals kept, `salary_source` | FR-23 | tests/unit/enrich/test_salary.py::test_extraction_cases (AC-23), hypothesis | T07 |
| T51 | Enrichment | Salary normalisation to annual GBP with configurable day/hour/month constants | FR-23 | tests/unit/enrich/test_salary.py::test_normalisation_constants_from_config; hypothesis monotonicity | T50 |
| T52 | Enrichment | Work model: structured beats text, conflict logged in provenance | FR-24 | tests/unit/enrich/test_work_model.py::test_structured_beats_text (AC-24) | T07 |
| T53 | Enrichment | Licensed-sponsor join (rapidfuzz) with recorded method and score; independent of text sponsorship signals | FR-25 | tests/unit/enrich/test_sponsorship.py::test_register_join_independent_of_text (AC-25) | T36 |
| T54 | Enrichment | Skills extraction from ESCO plus curated AI/ML alias lexicon, matched alias recorded | FR-26 | tests/unit/enrich/test_skills.py (AC-26) | T41 |
| T55 | Enrichment | Enrichment stage wiring: `enrichment_version` and per-field provenance | FR-27 | tests/unit/enrich/test_provenance.py (AC-27) | T48, T49, T51, T52, T53, T54 |
| T56 | CLI wiring | Curated layer build and offline `process --from raw|clean`; curated rebuild is identical | FR-28, FR-30 | tests/integration/test_layers.py::test_rebuild_curated_identical (AC-28); tests/integration/test_reprocess_offline.py (AC-30) | T55, T45, T47 |
| T57 | CLI wiring | Wire `sources list/enable/disable/check`, `ingest`, `run`, `report last` | FR-5, FR-32, FR-33 | tests/unit/test_cli_sources.py::test_sources_list_tiers (AC-5); tests/integration/test_run_report.py | T28, T12, T56 |
| T58 | CLI wiring | Fixture-backed end-to-end run with SQLite, no keys, zero LLM calls (G1 acceptance in CI) | FR-47; G1 | tests/e2e/test_run_no_keys.py::test_llm_calls_zero (AC-47) | T57, T30 |
| T59 | Snapshot v2 | Snapshot aggregates: role, seniority, work model, location, skills (rising/cooling), salary percentiles, sponsor share, week-over-week deltas; no row-level data | FR-37 | tests/integration/test_snapshot_aggregates_only.py (AC-37) | T56 |
| T60 | Snapshot v2 | Small-cell suppression (n<20, complementary suppression, `--min-cell` override recorded) | FR-38 | tests/unit/snapshot/test_suppression.py (AC-38), hypothesis | T01 |
| T61 | Snapshot v2 | Publication gate: `publication` x `snapshot.use` eligibility (unset fails closed), exit 3 on forced ineligible source, manifest with `use`, per-source counts, overdue-review check | FR-40, FR-43, NFR-8; T-16, T-32 | tests/unit/snapshot/test_publication_gate.py (AC-40); tests/integration/test_snapshot_manifest.py (AC-43) | T10, T59, T04 |
| T62 | Snapshot v2 | Attribution block, methodology note, non-commercial statement | FR-39 | tests/unit/snapshot/test_attribution_methodology.py (AC-39) | T61 |
| T63 | Snapshot v2 | Per-source series next to the combined series with source mix | FR-44 | tests/unit/snapshot/test_per_source_series.py (AC-44) | T59, T61 |
| T64 | Snapshot v2 | Charts (matplotlib): LinkedIn-sized PNGs, labelled axes, n and source footer | FR-41 | tests/integration/test_snapshot_outputs.py::test_png_per_chart (AC-41) | T59, T60 |
| T65 | Snapshot v2 | Email HTML and text (jinja2, autoescape), LinkedIn text under the character limit, rendered-output PII scan | FR-41; T-16 | tests/integration/test_snapshot_outputs.py::test_email_and_linkedin_text; ::test_rendered_pii_scan | T62, T64 |
| T66 | Snapshot v2 | Validation gate: NaN/inf, label collisions, empty cards, weekly-vs-rolling salary divergence; no output left on failure | FR-42 | tests/unit/snapshot/test_validation_gate.py (AC-42) | T64 |
| T67 | Snapshot v2 | Email send via SMTP and Resend (httpx), dry-run by default, masked recipient | FR-41 | tests/unit/test_email_send.py (AC-41) | T65 |
| T68 | Snapshot v2 | Wire `snapshot build` / `snapshot send`, exit codes, low-sample floor behaviour | FR-32, FR-40, FR-41 | tests/integration/test_snapshot_cli.py::test_forced_source_exits_3_and_writes_nothing | T61, T62, T63, T65, T66, T67 |
| T69 | Eval harness | Golden-set schema and hygiene checks (`provenance`, `label_quality: silver_ai|synthetic_known`, PII patterns) in `docs/evals/` | FR-35 | tests/eval/test_golden_set_hygiene.py (AC-35) | T21 |
| T70 | Eval harness | Synthetic sanity subset generator: postings, pairs and attribute cases from structured specs with ground truth known by construction; small fixed set committed per stage | FR-35 (D4) | tests/eval/test_sanity_subsets_known_truth.py | T69 |
| T71 | Eval harness | Agreement metrics (Cohen's kappa, PABAK) and golden-set manifest writer (labeller and adjudicator ids, prompt hashes) | FR-34, FR-35; EXP-016 | tests/eval/test_agreement.py::test_kappa_pabak_known_values | T69 |
| T72 | Eval harness | LLM adapters as extras: OpenAI-compatible (httpx) and Gemini (`google-genai`); recorded-response contract tests; no keys in CI | FR-47; ADR-0001 D3; EXP-005 | tests/unit/llm/test_adapters_contract.py | T06 |
| T73 | Eval harness | Labelling tool: two independent labellers, third-LLM adjudicator on disagreement or low confidence, dropped-item count; fake LLMs in tests | EXP-016; TEST_STRATEGY 5.2 | tests/eval/test_labelling_pipeline.py::test_adjudicator_only_on_disagreement | T71, T72 |
| T74 | Eval harness | Metrics harness core: stage 1-6 and 12 metrics (coverage, fetch success, freshness lag, schema-valid, completeness, pair P/R/F1, B-cubed, field F1, salary MAE, reprocess time, query p95), deterministic | FR-34 | tests/eval/test_baseline_harness.py::test_metric_functions | T56, T69 |
| T75 | Eval harness | `metrics baseline` command and report (JSON plus Markdown): pinned inputs, "vs silver labels", agreement, sanity-subset accuracy | FR-34 | tests/eval/test_baseline_harness.py::test_all_metrics_and_determinism (AC-34) | T74, T70, T08 |
| T76 | Eval harness | Freeze silver golden sets v0 (stages 3, 4, 5): run the labelling tool with the maintainer's keys (about GBP 2-5, maintainer approves spend), commit manifests | FR-35; EXP-016 | tests/eval/test_golden_set_hygiene.py on committed sets; kappa at least 0.6 recorded | T73, T75 |
| T77 | Eval harness | Write EXP-001 and run the baseline on the v0.x-equivalent configuration; record results, including negative ones | G3; EXP-001 | report committed; `atalanta metrics baseline` twice gives identical numbers | T76 |
| T78 | Ops and cutover | Dockerfile and scheduler-agnostic weekly entry (`atalanta run --weekly`); image runs dry-run with SQLite and no keys | FR-45 | tests/e2e/test_docker_weekly_dry_run.py (AC-45) | T68, T58 |
| T79 | Ops and cutover | Performance budget markers and NFR-1 measurement on a synthetic 100k-job load | NFR-1; EXP-004 | tests/eval/test_perf_budget.py (marker `perf`) | T74 |
| T80 | Ops and cutover | Docs: ToS quarterly-review runbook, README setup and usage, THREAT_MODEL status updates (T-30..T-32), LEARNINGS, SPEC-001 traceability statuses, ADR status check | NFR-8; CLAUDE.md DoD | docs link check; traceability table has no `Planned` rows for done tasks | T68, T77 |
| T81 | Ops and cutover | Railway shadow deployment: second service with its own Postgres, same-day cron, email to the maintainer only, DB snapshot before migrate; old job untouched [maintainer provides credentials] | FR-45; SPEC-001 section 12 | dry-run in the deployed container; secrets only in Railway env (T-18) | T78, T18 |
| T82 | Ops and cutover | Shadow period: two consecutive clean weekly runs (definition in SPEC-001 section 12), side-by-side comparison with the old snapshot, differences explained, source-mix change note drafted | G4 | run reports and manifests archived; maintainer review recorded [STOP] | T81, T80 |
| T83 | Ops and cutover | Cutover: switch email and LinkedIn draft to the new job, disable old cron, keep old service paused for four weeks, publish methodology note disclosing the series break | G4; SPEC-001 section 12 | checklist in the PR; rollback rehearsed (re-enable old cron) [STOP] | T82 |

Roadmap mapping: T01-T09 = M0; T10-T58 = M2 and M3 (ingestion and enrichment); T59-T68 and T78-T83 = M4; T69-T77 = M1 (baseline), where T74-T77 need the ported pipeline (T56) because the baseline is measured on the v0.x-equivalent configuration of the new engine. The M1 gate (baseline report) is therefore reached after T77, not at the start; this is a deliberate deviation from the ROADMAP order, forced by the harness needing something to measure.

### Progress
- [x] T01 scaffold package and tool config
- [x] T02 pre-commit with real revs
- [x] T03 GitHub Actions CI (workflow validated by test and actionlint; not yet run on GitHub, see section 12 item 6)
- [x] T04 settings via pydantic-settings, `.env.example`, redacting config renderer
- [x] T05 structured JSON logging with run context and redaction
- [x] T06 LLMClient protocol, NullLLM default, budgets and accounting
- [x] T07 domain models (`RawPosting`, `Job` v1, enums) and typed connector errors
- [x] T60 small-cell suppression (one-dimensional breakdowns; cross-tabs are not covered, see section 12 item 7)
- [x] T08 Typer CLI skeleton (all section 8.3 commands, exit codes, dry-run send, `config show`, `--min-cell` via `resolve_min_cell`)
- [x] T10 `SourcePolicy`, `Publication`, `SourceTier`, `RateLimit` with validation and 92-day staleness helper
- [x] T13 shared HTTP client A (User-Agent, per-source pacing and daily quota, retry with backoff and jitter, `Retry-After`, circuit breaker)
- [x] T16 storage tables (raw, reject, job, job_enrichment, run, employer, sponsor), SQLite engine factory, `clear_layer`, static ban on string-built SQL
- [x] T72 LLM adapters: OpenAI-compatible (httpx) and Gemini (`google-genai`, extra `llm-gemini`), contract tests on synthetic recorded-shape fixtures
- [x] T21 PII strip A (emails incl. obfuscated, UK and international phones, personal-profile URLs, handles); deterministic, bounded regexes, counts only
- [x] T23 normalise A: HTML to plain text (stdlib event parser, size-bounded), length cap with `truncated`, `description_hash`; new setting `description_max_chars`
- [x] T24 normalise B: company key (legal-suffix stripping, alias table), canonical URLs with de-duplication, UTC timestamp parsing
- [x] T25 normalise C: UK location parser (city, ITL1 region or nation, ISO country; raw string stays on the record) and a stop-word language detector
- [x] T41 bundled ESCO v1.2.1 (157 skills) and O*NET 31.0 (39 occupations, 1578 technology examples) extracts, 0.14 MB, with manifest (version, source, licence, attribution, SHA-256), loaders, `reference status`, and `scripts/fetch_reference_data.py`
- [x] T48 role-family rule classifier (ported, widened to the eight-value taxonomy, `other` fallback, description used only for generic titles)
- [x] T49 seniority rules (intern, junior, mid, senior, lead_plus; title first, then description words and years of experience)
- [x] T50 salary extraction (structured first, then text patterns; originals kept; `salary_source`; period cues and plausibility ported from the v0.x parser)
- [x] T52 work model (structured Lever/Ashby values beat text; text rules for title, location and description opening; conflict recorded for provenance)
- [x] T09 feature flag `features.cv_tailoring` (off by default; any command exits 1 with "not implemented in this version" when true)
- [x] T11 `Connector` protocol, `FetchContext` (run id, employer slice, cap, stamping `posting()` helper) and `FetchStats` (completeness flag for FR-31); `Employer` model added early in `domain/employer.py` for T20
- [x] T14 HTTP client B: conditional requests with `ResponseCache` (memory or disk), response size cap on decoded bytes, per-attempt time limit, declared-host allowlist (see section 12 item 16)
- [x] T15 HTTP client C: robots.txt check for sources with `checks_robots_txt` (once per host per run; disallow raises `PolicyViolation`; unreadable robots.txt blocks the fetch)
- [x] T17 Alembic baseline migration (explicit, portable types), programmatic `upgrade_to_head`, idempotent `db init` / `db migrate`, SQLite snapshot (backup API) before a pending migration on a populated database, drift test against `storage.tables`; `alembic` added (listed in section 7)
- [x] T19 run lock and run state (`storage/runs.py`: `run_session` with a single-row leased lock, `abandoned` marking for killed runs, per-stage transactions; `source_status` table and `record_source_result`; migration 0002)
- [x] T20 employer registry (`Employer` model with vendor and slug validation, `storage/employers.py`, `employers add/import/list`, duplicate and invalid-row report, `active_boards` filter)
- [x] T22 PII strip B (names by contact field and by pattern, known names removed everywhere, company name protected and never modified; `strip_raw_posting` combines A and B; integration no-PII-in-storage test)
- [x] T51 salary normalisation to annual GBP (`enrich/salary_annual.py`; day, hour and month constants in `SalarySettings`; missing currency read as GBP for UK sources with `currency_assumed_gbp` in provenance; non-GBP needs a configured rate, see section 12 item 20)
- [x] T54 skills extraction (`enrich/skills.py`; versioned `reference/data/skill_lexicon.json` with 175 skills, about 500 aliases and 7 case-sensitive aliases, validated on load; ESCO knowledge labels match too; longest-match word lookup, scan capped at 30,000 characters)
- [x] T69 golden-set schema and hygiene checks (`metrics/golden.py`: `GoldenItem`, `GoldenManifest`, `check_golden_set`; `docs/evals/README.md` documents the format; `silver_ai` and `synthetic_known`, provenance, PII scan of every file, kappa floor 0.6, SHA-256 freeze check)
- [x] T12 connector registry (`connectors/registry.py`: tiers, enabled state, credential check, policy re-validation, avoid refused) and policy catalogue (`connectors/catalogue.py`: LinkedIn, Indeed, Jooble, Careerjet as policy-only entries); CLI wiring stays in T57
- [x] T26 normaliser orchestrator (`normalise/pipeline.py`: strip first, then clean, parse and validate as `Job`; one reject reason per defect; `normalise/store.py` writes stripped raw rows, rejects and new clean jobs; language detected into `provenance["language"]`)
- [x] T29 ATS adapter base (`connectors/ats/bridge.py`: transport onto the shared client, `proxy=""`, typed error mapping, GET only; `connectors/ats/base.py`: `AtsConnector` with always-declared `allowed_hosts`, empty-board and 404 handling; `scripts/check_no_stealth_extras.py` run in CI on the full and base installs; sanitised fixtures in `tests/fixtures/ats/`)
- [x] T18 PostgreSQL backend (extra `postgres` = `pg8000`; plain `postgres://` and `postgresql://` URLs map to it; shared `db_engine` fixture runs the storage suite on SQLite and, with `ATALANTA_TEST_POSTGRES_URL`, on a throwaway schema; CI service-container job `postgres`)
- [x] T36 Home Office sponsor register connector (`connectors/sponsor_register.py`: CSV link discovery on the gov.uk page, 7-day cache window kept in the `sponsor` table, all-or-nothing table swap, `ParseError` keeps the previous table; per-source response cap added to the HTTP client)
- [x] T37 HN "Who is hiring?" connector (`connectors/hn.py`: Algolia search plus one item request per thread, UK top-level comments only, poster handle never stored, PII strip before yield; `connectors/fetching.py` shared status and JSON helpers)

## 5. Parallelism
Tasks in one wave have all dependencies in earlier waves and are independent of each other (no shared files beyond additive registrations), so they can run in parallel (separate branches or agents). Merge conflicts are limited to `pyproject.toml`, the registry and the CLI app; land those in small PRs first.

- Wave 0: T01
- Wave 1: T02, T03, T04, T05, T06, T07, T60
- Wave 2: T08, T10, T13, T16, T21, T23, T24, T25, T41, T48, T49, T50, T52, T72
- Wave 3: T09, T11, T14, T15, T17, T19, T20, T22, T51, T54, T69
- Wave 4: T12, T18, T26, T29, T36, T37, T38, T39, T42, T70, T71
- Wave 5: T27, T30, T31, T32, T33, T34, T35, T40, T43, T53, T73
- Wave 6: T28, T44, T46, T47, T55
- Wave 7: T45
- Wave 8: T56
- Wave 9: T57, T59, T74
- Wave 10: T58, T61, T64, T75, T79
- Wave 11: T62, T63, T66, T76
- Wave 12: T65, T77
- Wave 13: T67
- Wave 14: T68
- Wave 15: T78, T80
- Wave 16: T81
- Wave 17: T82
- Wave 18: T83

Independent lanes (can proceed concurrently after T01 and T07):
- Lane A, connector framework and HTTP client: T10-T15, then T29-T40 (the six ATS tasks T30-T35 and T36-T38, T40 are fully parallel after T29).
- Lane B, storage: T16-T20, T18 in parallel with T19-T20.
- Lane C, PII and normalise: T21-T25 parallel, joined at T26.
- Lane D, enrichment rules: T48, T49, T50-T51, T52 need only the schema (T07) and can start in wave 2; T53 waits for T36, T54 for T41.
- Lane E, pure snapshot parts: T60 (wave 1); T64 and T66 after aggregates.
- Lane F, eval tooling: T69-T73 (agreement, adapters, labelling, sanity generator) need no pipeline.
- Lane G, reference data: T41, T42.
Serial spine (cannot be parallelised): T26 -> T27 -> T28 -> T57 -> T58; T56 -> T59 -> T61 -> T68 -> T78 -> T81 -> T82 -> T83.

## 6. Requirement coverage
Every FR and NFR maps to at least one task (and, through SPEC-001 section 13, to an acceptance criterion and named test): FR-1 T07 T26; FR-2 T26; FR-3 T07 T11 T29; FR-4 T10; FR-5 T12 T57; FR-6 T30-T32; FR-7 T33-T35; FR-8 T20 T39; FR-9 T36; FR-10 T37; FR-11 T38; FR-12 T41 T42; FR-13 T40; FR-14 T13-T15 T29; FR-15 T21 T22 T26; FR-16 T23-T25; FR-17 T43; FR-18 T44; FR-19 T45; FR-20 T46; FR-21 T48; FR-22 T49; FR-23 T50 T51; FR-24 T52; FR-25 T53; FR-26 T54; FR-27 T55; FR-28 T16 T56; FR-29 T16-T18; FR-30 T56; FR-31 T47; FR-32 T08 T57 T68; FR-33 T28 T57; FR-34 T74 T75 T71; FR-35 T69 T70 T71; FR-36 T09; FR-37 T59; FR-38 T60; FR-39 T62; FR-40 T61 T68; FR-41 T64 T65 T67; FR-42 T66; FR-43 T61; FR-44 T63; FR-45 T78 T81; FR-46 T04; FR-47 T06 T58 T72. NFR-1 T79; NFR-2 T02 T03 T22; NFR-3 T13 T19 T27; NFR-4 T05 T28; NFR-5 T06; NFR-6 T01 T03 T18; NFR-7 T01-T03; NFR-8 T10 T61 T80.

## 7. New dependencies
Versions and dates are from PyPI on 2026-12-12; "last release" is the upload date of the newest release. Pin exact versions in `uv.lock` with hashes; Apache-2.0 compatibility checked by the T03 licence gate. Licences are as published on PyPI; I did not read each licence file.

| Package | Used for | Why not avoid it | Licence | Latest / last release | Maintenance |
|---|---|---|---|---|---|
| pydantic | Models at every boundary | CLAUDE.md requires it | MIT | 2.14.4 / 2026-11-19 | Very active |
| pydantic-settings | Config from env | CLAUDE.md requires it | MIT | 2.16.4 / 2026-12-03 | Active |
| typer | CLI | ADR-0001 D4 | MIT | 0.29.3 / 2026-11-26 | Active |
| sqlalchemy | One data layer for SQLite and Postgres | ADR-0001 D1 | MIT | 2.1.10 / 2026-12-04 | Very active |
| alembic | Versioned migrations | ADR-0001 D1 | MIT | 1.20.1 / 2026-10-22 | Active |
| httpx | HTTP client (also LLM adapters, Resend) | Async, testable, needed by ats-scrapers anyway | BSD-3-Clause | 0.29.0 / 2026-11-26 | Active |
| ats-scrapers (pulls pandas) | Six default-on ATS parsers behind our interface | ADR-0003; saves writing and chasing six parsers | MIT (pandas BSD-3-Clause) | 0.4.0 / 2026-11-19 (pandas 3.1.2 / 2026-11-30) | Active but young, single main maintainer, commercial backer; pandas is heavy (T03 measures install size) |
| beautifulsoup4 | Size-bounded HTML to text | stdlib `html.parser` alone is error-prone for descriptions | MIT | 4.15.0 / 2026-06-07 | Mature, slow cadence |
| datasketch | MinHash LSH (port of v0.x dedup) | Avoids hand-written LSH | MIT | 2.0.0 / 2026-07-05 | Moderate |
| rapidfuzz | Company-name matching for sponsor join | Fast, well-tested fuzzy matching | MIT | 3.14.7 / 2026-12-01 | Very active |
| matplotlib | Snapshot PNG charts | ADR-0001 D4 (core) | Matplotlib licence (PSF-based, permissive) | 3.11.2 / 2026-09-11 | Very active |
| jinja2 | Email HTML and text templates with autoescape | Safe templating | BSD-3-Clause | 3.1.6 / 2025-03 | Mature; last release over 9 months ago, acceptable for a stable library, watch for advisories |
| platformdirs | Cross-platform default data directory | Windows, macOS and Linux paths (NFR-6) | MIT | 4.14.10 / 2026-12-09 | Active |
| pg8000 (extra `postgres`) | Pure-Python Postgres driver | `psycopg` is LGPL-3.0 and `asyncpg` is async-only; pg8000 keeps the licence gate unambiguous and works with sync SQLAlchemy | BSD-3-Clause | 1.31.8 / 2026-12-03 | Active |
| google-genai (extra `llm-gemini`) | Gemini adapter for the labelling tool and later stages | Maintainer's current provider; optional | Apache-2.0 | 3.9.0 / 2026-12-10 | Active |
| Dev: pytest, pytest-cov, pytest-asyncio, hypothesis, respx, pytest-socket, time-machine, ruff, mypy, pre-commit, pip-audit, diff-cover | Test and quality gates | CLAUDE.md testing rules | MIT, MIT, Apache-2.0, MPL-2.0 (dev only, not distributed), BSD-3-Clause, MIT, MIT, MIT, MIT, MIT, Apache-2.0, Apache-2.0 | pytest 9.2.0, pytest-cov 7.1.0, pytest-asyncio 1.5.0, hypothesis 6.173.2, respx 0.23.1, pytest-socket 0.8.1, time-machine 3.6.0, ruff 0.17.7, mypy 2.4.1, pre-commit 4.7.0, pip-audit 2.10.1, diff-cover 12.0.0 (all released 2026) | respx is slowest (2026-04); all active |
| gitleaks (CI and pre-commit tool, not a Python dependency) | Secret scanning | CLAUDE.md requires it | MIT | repo pushed 2026-12-09 | Active |

Deliberately not added: LiteLLM and LangChain (ADR-0001), an LLM SDK for OpenAI-compatible endpoints (httpx is enough), a retry library (small own backoff), a logging library (stdlib plus a JSON formatter), `psycopg` (LGPL), ChromaDB, sentence-transformers and any `ml` extra (SPEC-002).

## 8. Test plan
- Pyramid per TEST_STRATEGY: unit first, integration on SQLite with a Postgres job (T18), a few e2e (T58, T78). No live network in CI (pytest-socket); connector fixtures are recorded and sanitised; the real-site check is a manual maintainer activity (`sources check`).
- Every acceptance criterion AC-1..AC-47 maps to the tests named in SPEC-001 section 13; the table in section 4 lists the first (RED) test per task. Hypothesis is used for PII strip, salary, suppression and parsers.
- Coverage 80% overall and 90% on changed lines (diff-cover); mypy strict; ruff; pip-audit; gitleaks; licence gate.
- Eval tests (`tests/eval`): golden-set hygiene, sanity subsets with known truth, agreement metrics, determinism of the baseline report, perf budget (marker `perf`, report only).
- Silver label caveat: baseline numbers are "vs silver labels"; the sanity subset accuracy is reported next to them (TEST_STRATEGY 5.2).

## 9. Risks
| # | Risk | Likelihood / impact | Mitigation |
|---|---|---|---|
| 1 | `ats-scrapers` changes, stalls, or misparses a default-on ATS | Medium / Medium | Pin, adapter-only usage, own fixtures, swap triggers in ADR-0003; first-party fallback is about a day per ATS |
| 2 | pandas makes the base install heavy and slow to import | High / Low | Measure in T03; accept or swap to first-party connectors (ADR-0003 trigger) |
| 3 | Provider terms change or the non-commercial reading is challenged | Medium / High | ADR-0002 residual risk; quarterly review gate (T61, T80); `never` override; no revenue; solicitor review before M7 |
| 4 | Silver labels mislead (shared LLM bias) | Medium / Medium | Two families plus adjudicator, kappa and PABAK, synthetic sanity subset, interval-based claims (T69-T77) |
| 5 | Labelling spend or key handling | Low / Low | Estimated GBP 2-5 for the first sets; run only on the maintainer's approval (T76); keys from env, never logged |
| 6 | Series break versus the old Railway snapshot confuses readers | High / Medium | Shadow period, side-by-side comparison, disclosed in the methodology note (T82, T83) |
| 7 | Windows or macOS differences (paths, SQLite locking, robots caching) | Medium / Low | CI matrix from T03; platformdirs |
| 8 | A task exceeds half a day (e.g. T26, T29, T44, T59) | Medium / Low | Split when RED tests are written; do not stretch scope |
| 9 | Postgres vs SQLite dialect drift | Medium / Medium | Same suite on both (T18); Core only; no dialect-specific SQL without a test |
| 10 | Package rename late in the project breaks imports and docs | Low / Low | Single import root, mechanical rename, done before first public push |

## 10. Rollback
- The new engine is additive: separate repo, separate Railway service and Postgres. The old job and its DB are unchanged. Roll back by disabling the new cron and re-enabling the old one (rehearsed in T83); the old service stays paused, not deleted, for four weeks after cutover.
- Schema: Alembic migrations are forward-only; T17 takes a DB snapshot before migrating, and the runbook documents restore. Feature flags default off (`cv_tailoring`, opt-in connectors).
- A wrong published snapshot: correction note and re-run from the manifest (SPEC-001 section 12). A source objecting or changing terms: set it to `never`, rebuild.
- Per task: one PR per task, revertable; no task changes the old repo.

## 11. Threat-model impact
Update `docs/THREAT_MODEL.md` when each of these lands (T80 closes the loop): new trust boundaries and integrations (external fetchers T13-T15 and T29-T40, SMTP/Resend T67, DB T16-T18, Railway T81); T-16 and T-32 (publication gate, ToS drift) at T61; T-17 (PII strip) at T22; T-30 (`ats-scrapers` supply chain and stealth extras) at T29; T-31 (silver labels) at T69-T77; T-14 and LLM02 (CV privacy default: only the `LLMClient` rule applies in this plan, via T06); T-07, T-22, T-23, T-25 (limits, rate limits, isolation, declared hosts) at T13-T14 and T27. Statuses stay Planned until a named test exists for the control.

## 12. Assumptions and open items
1. The six default-on ATS endpoints stay unauthenticated (SPEC-001 assumption 1); R-03 gaps on their terms are unresolved (SPEC-001 question 2).
2. `ats-scrapers` exposes the structured salary and workplace fields AC-6 needs; unverified until T30-T32 fixtures run.
3. `publication` values for The Muse, JobSpy, Lightcast and Companies House are my inference from the D1 decision and R-03, not maintainer decisions; confirm in T12.
4. SPEC-001 open questions 2, 4, 5, 6, 7, 8 and 9 stay open and block nothing before the task that needs them: question 5 (ONS licence) before T42; 6 (name) before the first public push; 7 (seed list size) before T39; 8 (hard-fail policy) before T28; 9 (shadow recipients) before T81.
5. The maintainer provides Railway, SMTP/Resend and labelling keys at T76 and T81; none are stored in the repo.
6. T03: the CI workflow has not run on GitHub yet (nothing is pushed). It is checked by `tests/unit/test_ci_workflow.py` and `actionlint` only. Actions are pinned by commit SHA at the latest release tags resolved on 2026-12-12 (checkout v7.0.1, setup-uv v10.4.2, gitleaks-action v3.0.0); re-resolve and bump quarterly. `gitleaks-action` may need a `GITLEAKS_LICENSE` secret if the repo moves to an organisation. The `postgres` service-container job is added in T18, and the Docker build job with T-Docker work later.
7. T60: suppression covers one-dimensional breakdowns that sum to a published total. Two-dimensional tables (for example role family by seniority) would need a row/column complementary rule; T59/T62 must either avoid cross-tabs or extend `suppress_breakdown` first. Also, with a published total, a lone small cell causes the smallest visible cell to be hidden as well, so AC-38's "20 shows its value" holds only when that cell is not the complementary pick; the test uses `total_published=False` for that case.
8. T08: unimplemented commands exit 1 and name the task that will implement them. `snapshot build --out` will need the FR-32 dry-run-by-default rule for paths outside the data dir when T68 implements it; `snapshot send` already defaults to dry-run.
9. T13: the User-Agent names the project and version but has no contact URL because the repository URL and package name are not final (open question 6); add it before the first public push. A 429 is retried after `Retry-After` (AC-14) rather than stopping at once as THREAT_MODEL T-22 words it; 401/403 stop immediately, and a `Retry-After` above 120 s raises `RateLimited` instead of waiting. THREAT_MODEL T-22 was reworded to match when T14 landed.
10. T16: column placement is a design choice for the migration (T17) to freeze. The clean `job` table keeps as-posted structured salary and `employment_type`; `job_enrichment` holds `work_model`, `salary_source`, annualised GBP salary, role family, seniority, skills, sponsor and agency flags, so the curated layer can be rebuilt from clean alone (FR-28, FR-30). `salary_source=text` extraction (T50) may need extra columns. Timestamps are stored through a `UtcDateTime` type that rejects naive datetimes. The engine factory passes non-SQLite URLs straight to SQLAlchemy; the `pg8000` driver mapping and the Postgres CI job are T18. `source_status`, `dedup_merge` and `snapshot_manifest` are created by the tasks that need them (T19, T44, T59).
11. T72: the fixtures in `tests/fixtures/llm/` are synthetic responses written to each vendor's documented format, not captures from live calls (no keys were available or used); re-record against the real APIs during the EXP-005 run and compare. The `llm-openai` extra is empty because httpx is a core dependency. `LLMSettings` gained `model`, `base_url` and per-million-token prices (needed for the cost cap; `0` means unpriced, so only the call cap applies). Two existing tests in `tests/unit/test_llm_protocol.py` were adjusted, not weakened: they assumed no adapter module existed (an import-order dependency and a missing `openai` adapter); they now clear `sys.modules` or simulate a missing adapter, and assert the same behaviour. The Gemini contract tests skip when `google-genai` is not installed; CI installs all extras.
12. T23: `beautifulsoup4` (listed in section 7) was not added. A tree builder is quadratic on deeply nested input (measured: `insert_after` took 11 s at 10,000 nested tags), so the stdlib `html.parser` event interface is used instead; it is linear and needs no dependency. Drop the bs4 row from section 7. The cap is the new setting `description_max_chars` (default 15000), which T26 passes to `clean_description`; `description_hash` covers the full normalised text, not the capped text.
13. T25: `Job` (schema v1) has no language field, and adding one would change the frozen schema, so `detect_language` returns an ISO 639-1 code or None and T26 should store it under `provenance["language"]`. Region values are English ITL1 region names plus Scotland, Wales and Northern Ireland; country is ISO alpha-2 (`GB`). Postcode areas give a city only where one city dominates the area (for example M, EH, G), so `SK` gives North West but no city. The place tables are hand-written from public geographic knowledge and have not been checked against the ONS lookup; extend them when T26 fixtures show gaps.
14. T41: ESCO's bulk download needs an email form, so the extract comes from the public ESCO web service (pinned to v1.2.1, 50 search terms, hits kept only when a label contains the term; one request per second) via `scripts/fetch_reference_data.py`, which also rebuilds the O*NET extract from the official CSV files. O*NET's attribution is the wording on its database page; the ESCO licence and attribution wording is my understanding of its terms because its legal pages returned HTTP 429 during the task, so the maintainer should confirm it before the first public release (flagged in `manifest.json` notes). The ESCO extract is deliberately small (157 skills); T54's curated AI/ML alias lexicon must supply modern terms (PyTorch and similar are not ESCO concepts). `reference status` shows ONS as 'not fetched yet' until T42.
15. T50: extraction returns amounts exactly as found. Currency stays None when the source does not state one (for example "50-60k" or "30 per hour"); AC-23 expects annual GBP for these, so T51 must treat a missing currency as GBP for UK-focused sources and record that assumption in provenance. A salary with no known period gets `SalaryPeriod.UNKNOWN` (and no annual figure in T51); `period=None` means no salary. Uncued figures below 5,000 are dropped as non-salary (so "£400-£500" with no cue is ignored), and only the first 20,000 characters are scanned. Weekly pay is not in the `SalaryPeriod` enum and maps to unknown.
16. T14: `for_source(..., allowed_hosts=...)` is optional and `None` means unrestricted (existing tests and ad-hoc use); the runner (T27) and the ATS bridge (T29) must always pass the declared hosts, and T-25 should only move off Planned once they do. Exact host match, case-insensitive; redirects are never followed, so an off-host redirect cannot widen access. Limits (defaults 10 MiB decoded body, 60 s per attempt including body read) are `HttpClient` arguments, not settings yet; an oversize body raises `ParseError` without retry and does not count towards the circuit breaker. The `ResponseCache` is in memory unless a directory is passed; the runner should pass a directory under `data_dir` so weekly runs can revalidate. Requests with an `Authorization` header are never cached; API keys passed as query parameters are part of the cache key hash but never of a file name or log line.
17. T19: the lock is a database row with a 12-hour lease and no heartbeat, so a run that exceeds the lease can be taken over by a second one; the weekly pipeline is expected to take minutes, but T27 should pass a longer `lease` if that changes. `run_session` records a block that raises as `failed` with only the exception type in the report. `test_layers.py::EXPECTED_TABLES` gained `run_lock` and `source_status` (new tables, not a weakened assertion).
18. T20: `employer_id` is `e_` plus 16 hex characters of a SHA-256 over the board (vendor and lower-cased slug) or, for an employer without a board, the normalised company name, so re-imports and case variants of a slug are duplicates. A board needs both vendor and slug (validated to `[A-Za-z0-9._-]`, at most 100 characters, because the slug goes into request URLs); vendors are limited to the six default-on ATS names. T39 should ship the seed list in this CSV format. The CLI needs the schema first and says `db migrate` otherwise; CSV files are capped at 2 MiB and 20,000 rows.
19. T22: strip B is regex and field rules only (no NER; the threat model's "regex plus NER" is not delivered, and no model dependency was added). Names are caught only after a contact cue or sign-off, in contact-like payload keys, or when a name found in a field recurs in text; a bare name in free prose with no cue is not found. Known limitation: a contact cue followed by a capitalised company name ("Contact Google") loses that word. The strip lives in `pii/names.py` and `pii/posting.py` rather than `strip.py` to keep files small; the normaliser (T26) must call `strip_raw_posting` before the first write.
20. T51: FR-23 asks for annual GBP but names no exchange-rate source, and a bundled rate table would go stale. `salary.fx_to_gbp` is empty by default, so EUR and USD pay keeps its original values and gets no annual GBP figure (status `no_fx_rate` in provenance) until the user sets rates. Weekly pay is not in the schema and stays unknown (item 15). Defaults are 220 working days and 7.5 hours a day (the v0.x constants, 1,650 hours a year); a day rate of GBP 400-500 therefore gives 88,000-110,000. Open question for the maintainer: whether the snapshot should show non-GBP salaries at all.
21. T54: the ESCO extract is phrase-heavy (for example "maintain pricing database"), so only ESCO preferred labels of type knowledge with at most three words and no brackets are matched directly, minus an exclusion list kept in the lexicon file; ESCO's alternative labels are not used. Curated skills link to ESCO concepts by URI where one exists (Python, SQL, machine learning and others). `skill_lexicon.json` is our own work (Apache-2.0) and is deliberately not in the third-party `manifest.json`, which lists only licensed datasets. Ambiguous words are handled by multi-word aliases ("R programming", "Go language", "apache spark") or case-sensitive aliases ("RAG", "MCP", "Rust"); bare "R", "Go", "Spark" and "Ray" are not matched. Known gap: skills written only in prose ("experience building recommendation systems") are matched only if an alias covers the phrase. The lexicon needs a periodic refresh as new tools appear; the `version` field records the revision.
22. T69: no golden set is committed yet (T70 adds the synthetic sanity subsets, T76 the silver sets), so `test_committed_sets_pass` is vacuous until then; the hygiene logic is tested on sets built in temporary folders. The PII scan reads every file under `docs/evals/` as text and applies strips A and B, so a set may contain no emails, phones, profile URLs, handles or contact-cue names even when synthetic; synthetic items should avoid them. Binary files in `docs/evals/` are reported as unexpected. The kappa floor of 0.6 comes from TEST_STRATEGY 5.2 and is checked on the manifest only; recomputing kappa from labels is T71. The wording rule (no "gold" or "human-labelled" in README.md and rubric.md unless the line negates it) is a plain regex, so it catches the obvious cases only.
23. T12: the catalogue holds only the four `avoid` entries. `publication` values for The Muse, JobSpy, Lightcast and Companies House (item 3) are still unconfirmed: they are set in code next to each connector when it is built, and no maintainer confirmation was given, so they remain inference. `avoid` ToS review dates are 2026-12-12 (the R-03 reading); the Jooble and Careerjet terms were never obtained, which their notes say. Enabled state lives in memory (`enabled`/`disabled` constructor arguments); persistence is T57. The `sources` CLI stubs now point at T57.
24. T26: `Job` mixes clean and enrichment fields, so the normaliser fills the enrichment ones with neutral values (`work_model` unknown, `role_family` other, `seniority` unknown, `enrichment_version` "unenriched", `salary_source` structured or none) and the enrichment stage (T55) replaces them. `provenance` (language, PII counts) exists only on the in-memory `Job`: the clean `job` table has no provenance column, so T55 must persist it in `job_enrichment`. A posting is rejected for an empty title, missing company, a present-but-unparseable date, or a missing/invalid source URL (the apply URL is the fallback), or any `Job` validation failure (reason names fields, never values); a missing date is not a reject. `job_id` is `j_` plus 24 hex of SHA-256 over (source, source_job_id). A job already in the clean layer is counted as `existing` and left untouched; the `last_seen_at` update is T43.
25. T29: measured for the ADR-0003 follow-up (Windows, Python 3.12): `ats-scrapers` plus pandas, numpy, python-dateutil and tzdata add about 75 MB to the environment, and `import ats_scrapers` takes about 1 s because it imports pandas. `import atalanta` does not import it (only the ATS adapters do). Not a swap trigger by itself. Facts that shaped the adapter: `LeverScraper.__init__` has no `transport` argument, so the bridge sets the attribute after construction (the base class declares it); the library retries any non-`ScraperError` exception three times, so our typed errors travel inside a `ScraperError` subclass to avoid triple retries; its HEAD page checks (Lever board page, Ashby hosted pages) cannot go through our GET-only client, fail closed, and the library treats that as inconclusive, so they are skipped and no extra hosts are contacted; Greenhouse's board-name lookup is avoided by passing `company_name`. A 404 maps to the new `BoardNotFound` (a `SourceUnavailable`, status 404) which the adapter base skips per employer with the fetch marked incomplete; an empty board also marks the fetch incomplete (the "suspicious" flag needs the previous run, which is T47's job). Fixtures: Greenhouse `anthropic` (the `deepmind` slug answered 404), Lever `palantir`, Ashby `elevenlabs`; neither the Lever nor the Ashby board published structured pay, so T31 and T32 must record fixtures that do (AC-6). Concrete connectors declare `allowed_hosts` and must include every host their scraper contacts (T30-T32 to confirm per vendor).
26. T18: the PostgreSQL leg of the storage suite is skipped unless `ATALANTA_TEST_POSTGRES_URL` is set. It was run once locally against a throwaway PostgreSQL started with the `pgserver` wheel (not a project dependency; version not recorded), where all 41 PostgreSQL tests passed after three test fixes (pg8000 raises `ProgrammingError`, not `IntegrityError`, for a CHECK violation; the SQLite snapshot assertions are branch-aware). The CI `postgres` job has not run on GitHub (nothing is pushed) and uses the image tag `postgres:18` without a digest, which I could not resolve offline; pin a digest at the first push. The fixture isolates each test in its own schema (`SET search_path` on connect), so a developer's `public` schema is never touched, but the database user needs `CREATE` on the database. PostgreSQL pre-migration snapshots are still the host's job (`snapshot_sqlite` returns None), as the runbook already says.
27. T36: the register CSV is 10.9 MB (2026-12-12), above the shared 10 MiB response cap, so `HttpClient.for_source` gained an optional `max_response_bytes` (the sponsor connector declares 32 MiB; other sources keep the default). The connector is a reference source: `fetch` yields no postings and the runner (T27/T56) must call `refresh_register(client, conn, now=..., max_age=...)` inside a stage transaction. The cache window is read from the table itself: `sponsor.register_date` stores the load time, not the register's publication date (which is only in the CSV file name). The page link is accepted only for https on `assets.publishing.service.gov.uk` ending in `.csv`. The real file has leading and trailing spaces, CRLF line endings, quoted commas, several routes (Skilled Worker, Global Business Mobility, Ministers of Religion, Creative Worker) and one row per organisation and route, so the same organisation can appear more than once; T53 should match on `org_name_norm` and treat duplicates as one sponsor.
28. T37: the connector uses the HN Search API by Algolia (`search_by_date` for the newest `whoishiring` threads, then `items/{id}` for the whole tree: one 0.4 MB request per thread), not scraped HTML, so `checks_robots_txt` is false (the host has no robots.txt) and the policy ToS link is YC's legal page. UK filter: a comment is kept when its first line names a UK country or one of 12 UK cities; free-text first lines are filtered the same way but give no company or title. The strip catches names after contact cues ("Contact Jane Doe") and the poster handle, but not a bare name in running prose ("ask Jane Doe"); that is the strip B trade-off from T22, shown in the fixture notes. Salary pound signs arrive from HN as U+FFFD.
