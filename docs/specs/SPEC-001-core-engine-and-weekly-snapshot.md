# SPEC-001: Core job-intelligence engine and weekly market snapshot
| Field | Value |
|---|---|
| Status | Approved (2026-12-12) |
| Owner | Repo maintainer |
| Created / Updated | 2026-12-12 / 2026-12-12 (decisions D1-D5 applied) |
| Related | ADR-0001 (architecture and stack, Accepted); ADR-0002 (snapshot source publication policy, Accepted); ADR-0003 (ATS connector library, Accepted); PLAN-001; EXP-001 (baseline measurement of the v0.x pipeline), EXP-002 (dedup pair classifier), EXP-003 (enrichment methods) are proposed IDs registered in R-00, not yet written; research R-03, R-04; ROADMAP M0-M4 |

## 1. Problem
The maintainer's v0.x pipeline (private repo) works but cannot be open-sourced or trusted as a base for new features:

- It is tied to one person: the Gemini key is mandatory, CV/skill data is personal, and the scout-to-tailor flow assumes a single user.
- Source legality is implicit. Connectors have a daily quota but no declared terms-of-service posture, no publication policy (may the source appear in published aggregates, and under what condition), and no review date. R-03 shows that several sources (Adzuna, DWP Work Hub, Reed) restrict commercial or aggregate publication, and that LinkedIn/Indeed automation is prohibited.
- Failures are swallowed. The old `safe_search` catches every exception and returns an empty list, so a dead source looks like "no jobs" (old `connectors/base.py`).
- Dedup keys on `title|company|location`, which misses reposts across boards. A MinHash layer was added later, but there is no measured precision/recall (R-04 Stage 2 reports lexical methods at about F1 0.55 on cross-board ads).
- No stage has a baseline metric, so no later change can be shown to help (ROADMAP "First-principles stage map").
- The weekly snapshot (email plus carousel PNGs) runs on Railway from the old repo and has produced contradictory salary figures before (see the divergence guard in old `analytics/validation.py`).

Who is hurt: the maintainer (cannot safely open-source or evolve), future self-hosting users (no clean engine to build on), and readers of the weekly snapshot (source bias and small-sample numbers are not disclosed).

## 2. Goals and success metrics
- G1: A self-hoster can run `odyssean run` with SQLite and no paid API keys and get deduplicated, enriched UK AI/ML postings from the default-on sources. Metric: the acceptance run in AC-45 passes in CI with recorded fixtures, and manually against live sources on a clean machine.
- G2: Every source declares its policy; no connector can run, and no snapshot can publish, outside that policy. Metric: 100% of registered connectors pass the metadata validation test (FR-4); the snapshot excludes 100% of sources that its `use` setting does not permit (`never` always; `aggregate_noncommercial` unless `use: noncommercial`) in tests (FR-40).
- G3: Every pipeline stage in the ROADMAP stage map for stages 1-6 and 12 has a recorded baseline number. Metric: `odyssean metrics baseline` produces a report with all metrics in FR-34 on the v0.x-equivalent baseline configuration.
- G4: The snapshot v2 replaces the Railway job (ROADMAP M4 gate). Metric: two consecutive clean weekly runs of the new job (definition in section 12).
- G5: No personal data enters the repo or the published snapshot. Metric: PII-strip test suite (FR-15) passes; gitleaks and fixture review clean; snapshot contains no cell with n<20.

## 3. Non-goals
- CV upload, parsing, redaction, matching, explanations, gaps, local UI (SPEC-002). Privacy stance fixed now (decision D2): CV processing is local by default; a cloud LLM may receive only redacted CV text, and only after an explicit config opt-in plus a first-use consent prompt.
- Assisted apply, Playwright form filling, approval queue (SPEC-003).
- CV tailoring. Only the feature flag stub (FR-36) is in scope. The Tailor agent and LaTeX/PDF compilation are not ported.
- Choosing the final dedup, skills, seniority or salary method by experiment. This spec requires a working, ported baseline plus the harness to measure it. Method changes come from EXP-002/003 and later specs.
- Direct LinkedIn/Indeed access of any kind. Jooble and Careerjet connectors (tier avoid).
- A hosted multi-user service, user accounts, auth.
- Vector search / pgvector (SPEC-002 needs it; ADR-0001 leaves it optional).
- Employer discovery beyond a user-curated employer list plus sponsor-register seeding. Common Crawl slug enumeration and Companies House SIC discovery are later work.

## 4. Users and stories
- As a self-hoster, I want to install the tool and run one command so that I get a local database of current UK AI/ML jobs without paying for any API.
- As a self-hoster, I want each source to tell me its terms, rate limit and attribution so that I know what I am allowed to do with the data.
- As a self-hoster, I want risky or key-gated sources off until I enable them so that I do not breach terms by default.
- As a self-hoster, I want a run report that says which sources failed and why so that "no results" is never confused with "source broken".
- As the maintainer, I want to run a weekly snapshot, declared non-commercial, that uses every source whose publication policy permits it, publishes aggregates only and credits each source, so that I can post it on LinkedIn with a defensible methodology.
- As the maintainer, I want the old Railway job to keep running until the new one has proven itself so that there is no gap in the weekly series.
- As a contributor, I want a small, typed connector interface and a metrics harness so that I can add a source and show it did not degrade quality.

## 5. Functional requirements
Priority: P0 = needed for the MVP and the M4 gate; P1 = needed for a good v0.1 release; P2 = nice to have, may slip.

| ID | Requirement (MUST/SHOULD/MAY) | Priority |
|---|---|---|
| **Canonical schema** | | |
| FR-1 | The system MUST define one canonical `Job` Pydantic model (section 8.1) with a `schema_version`, and all connectors MUST output `RawPosting` records that the normaliser converts into it. | P0 |
| FR-2 | The system MUST validate every record against the schema at the normalise boundary. Invalid records MUST be written to a `rejects` table with the reason and MUST NOT enter the clean layer. | P0 |
| **Connector framework and source policy** | | |
| FR-3 | The system MUST define an async `Connector` interface (section 8.2) that yields `RawPosting` records, reports its own fetch stats, and raises typed errors (`SourceUnavailable`, `RateLimited`, `PolicyViolation`, `ParseError`). | P0 |
| FR-4 | Every connector MUST declare a `SourcePolicy` (section 8.2) with `tier`, `tos_url`, `tos_reviewed_on`, `rate_limit`, `publication` (`aggregate_ok`, `aggregate_noncommercial` or `never`), and a non-empty `attribution` (required unless `publication` is `never`). A connector missing or with an invalid policy MUST fail registration. | P0 |
| FR-5 | The system MUST support three tiers. `default_on` runs without configuration. `opt_in` runs only when the user explicitly enables it and supplies required credentials. `avoid` has no shipped connector: the registry MUST refuse to register or enable a connector with tier `avoid`, and `sources list` MUST show avoided sources with the reason. | P0 |
| FR-6 | The system MUST ship default-on connectors for the Greenhouse, Lever and Ashby public job-board endpoints. They MAY be implemented with the `ats-scrapers` library behind the `Connector` interface, under the conditions in ADR-0003 (pinned, base install only, requests routed through the shared client of FR-14); the interface, not the library, is the contract. | P0 |
| FR-7 | The system SHOULD ship default-on connectors for the SmartRecruiters, Workable and Personio public job-board endpoints. | P1 |
| FR-8 | The system MUST maintain an employer registry (company name, ATS vendor, board slug, optional Companies House number, `active` flag) that ATS connectors read. The user MUST be able to add, import (CSV) and list employers. A small seed list of employers with public boards MUST ship, containing only company and board slug (no personal data). | P0 |
| FR-9 | The system MUST ship the Home Office sponsor register as a default-on reference connector that loads the licensed-sponsor list into a sponsor table, with a cache and a refresh interval. | P0 |
| FR-10 | The system SHOULD ship a default-on HN "Who is hiring" connector that applies FR-15 before storing anything. | P1 |
| FR-11 | The system SHOULD ship an opt-in DWP Work Hub connector (changed from default-on on 2026-12-12: the site returned HTTP 403 to our honestly identified User-Agent, and we do not disguise clients; see LEARNINGS) limited to a low request rate and personal-use configuration, with `publication=aggregate_noncommercial` and the DWP attribution text. | P2 |
| FR-12 | The system MUST bundle ESCO and O*NET data with attribution and use them as reference vocabularies, and MUST bundle ONS vacancy statistics as context series (fetched at run time or cached) with attribution. | P1 |
| FR-13 | The system SHOULD ship opt-in connectors for Adzuna and Reed (ported from v0.x, requiring the user's own key), disabled until configured, each with `publication=aggregate_noncommercial` and its attribution text. Other opt-in sources listed in R-03 (Companies House, The Muse, JobSpy, search-proxy connectors, Workday cxs, Recruitee, Teamtailor RSS, Lightcast) MAY ship later and MUST follow the same interface. | P1 |
| FR-14 | Every HTTP fetch MUST go through one shared client that sets an identifying User-Agent, enforces the connector's `rate_limit`, honours HTTP 429/`Retry-After`, caches with conditional requests (ETag/If-Modified-Since) where supported, and checks robots.txt for non-API (HTML/RSS) sources. | P0 |
| **PII and normalisation** | | |
| FR-15 | The system MUST strip personal data from postings before any persistence (raw layer included): email addresses, phone numbers, social handles and URLs to personal profiles, and recruiter or poster names where identifiable by field or by pattern. Stripping MUST be deterministic and MUST NOT call an LLM or external service. | P0 |
| FR-16 | The normaliser MUST produce: cleaned plain-text description (HTML removed, whitespace normalised, length-capped with a recorded `truncated` flag), parsed location (city/region/country, UK-focused, plus raw string kept), normalised company name (suffix stripping, alias table), UTC timestamps, and de-duplicated canonical URLs. | P0 |
| **Dedup** | | |
| FR-17 | The system MUST de-duplicate exactly, on a stable key from normalised company, normalised title and location, and across runs by `(source, source_job_id)`. A repeat sighting MUST update `last_seen_at` and not create a new job. | P0 |
| FR-18 | The system MUST de-duplicate fuzzily with the ported MinHash LSH baseline (128 permutations, 4-word shingles, Jaccard threshold 0.85, title excluded from shingles, company plus the first 200 characters of description), assigning duplicates a `dedup_cluster_id` with one canonical member. Parameters MUST be configuration, not literals. | P0 |
| FR-19 | Every merge MUST be auditable: the system MUST record which rule merged which postings and the similarity value, and MUST allow re-running dedup from the clean layer without refetching. | P1 |
| FR-20 | The system SHOULD flag recruitment-agency postings (via an alias list) so that cross-company duplicates are visible, without merging them in the baseline. | P2 |
| **Enrichment baseline** | | |
| FR-21 | The system MUST assign a `role_family` from a defined taxonomy (at minimum: ML engineer, data scientist, AI engineer, data engineer, research, MLOps, analyst, other) using the ported rule-based classifier, and MUST set `other` rather than guessing when no rule matches. | P0 |
| FR-22 | The system MUST assign `seniority` from {intern, junior, mid, senior, lead_plus, unknown} using title and description rules. | P0 |
| FR-23 | The system MUST extract salary and normalise it: source structured fields first, then text patterns. It MUST store the original values, currency, period, and a derived annual GBP range, and MUST mark `salary_source` (structured, text, none). Hourly/daily/annual conversion constants MUST be configuration. | P0 |
| FR-24 | The system MUST derive `work_model` in {remote, hybrid, onsite, unknown}, preferring structured fields (Lever `workplaceType`, Ashby `isRemote`/`workplaceType`) over text rules. | P0 |
| FR-25 | The system MUST set `employer_is_licensed_sponsor` (true/false/unknown) from the sponsor register using company-name matching with a recorded match method and score, and MUST keep this separate from the text-derived `offers_sponsorship` and `citizens_only` signals. | P0 |
| FR-26 | The system SHOULD extract a skill list using a bundled lexicon of ESCO plus curated AI/ML aliases, stored as canonical skill labels with the matched alias. | P1 |
| FR-27 | Each enrichment output MUST record `enrichment_version` and a confidence or provenance field so that later methods (EXP-003) can be compared and stored side by side. | P1 |
| **Storage** | | |
| FR-28 | The system MUST persist data in three layers: `raw` (source payload after PII stripping, per fetch), `clean` (normalised and deduplicated `Job` rows), and `curated` (enriched jobs plus aggregates used by the snapshot). Each layer MUST be rebuildable from the layer below. | P0 |
| FR-29 | The system MUST support SQLite (default, no server) and PostgreSQL through one SQLAlchemy data layer, with versioned migrations applied by `odyssean db migrate`. All queries MUST be parameterised. | P0 |
| FR-30 | The system MUST support reprocessing: `odyssean process --from raw` or `--from clean` rebuilds downstream layers without network access. | P1 |
| FR-31 | The system MUST record job lifecycle (`first_seen_at`, `last_seen_at`, `closed_at` when a posting disappears from a complete fetch of its source) so posting persistence can be computed. | P1 |
| **CLI and run report** | | |
| FR-32 | The system MUST provide a Typer CLI with the commands in section 8.3, working from a clean install with `--help` for every command. The default of every command that can send email or write outside the data directory MUST be dry-run. | P0 |
| FR-33 | Every run MUST produce a machine-readable run report (JSON) and a human summary: per-source status (ok / degraded / failed / skipped with reason), counts per stage (fetched, rejected, deduped, enriched), duration, retries, LLM calls and cost, and policy warnings (for example ToS review overdue). | P0 |
| **Weekly snapshot** | | |
| FR-34 | The system MUST provide a baseline metrics harness (`odyssean metrics baseline`) that measures and records, per stage: source coverage against a labelled sample, fetch success %, freshness lag, cost per 1k jobs, schema-valid %, field completeness %, dedup pairwise precision/recall/F1 on a labelled pair set, enrichment accuracy or F1 on a golden set (role family, seniority, remote, salary, sponsorship), reprocess time and query p95. Labelled sets are silver (AI-labelled, decision D4): reports MUST say "vs silver labels", MUST include the labelling agreement (kappa, PABAK) recorded in the set manifest, and MUST report accuracy on the synthetic sanity subset of FR-35 separately. Output MUST be JSON plus a Markdown report, with pinned inputs (data snapshot ID, seed, config hash, command). | P0 |
| FR-35 | The harness MUST accept golden sets from `docs/evals/` in a documented format. Sets are labelled by two different LLMs independently, with a third LLM adjudicating disagreements and no human adjudication (decision D4); they are named "silver (AI-labelled)" in every doc and report, and the manifest records labeller and adjudicator model versions, prompt hashes, kappa and PABAK. Each stage set MUST also carry a small fixed `sanity/` subset that is synthetic with ground truth known by construction (generated from structured specs) and checkable by hand. Golden sets committed to the repo MUST be synthetic or from public non-personal sources only. | P0 |
| FR-36 | CV tailoring MUST exist only as a feature flag `features.cv_tailoring` that defaults to false. When false the system MUST NOT import tailoring code, read CV files, or call any LLM for tailoring. When true in SPEC-001 builds the system MUST exit with a clear "not implemented in this version" error. | P0 |
| FR-37 | The system MUST build a weekly snapshot (`odyssean snapshot build`) that computes aggregates only, over the OPEN roles of the ISO week (canonical postings live at any point in the week: first seen on or before its last day and not closed before its first day; Amended 2026-12-12 (ADR-0008): previously new postings), with new postings in the week as a secondary figure: counts and shares by role family, seniority, work model, location, top skills, rising/cooling skills, salary percentiles, sponsor-licensed share, week-over-week deltas (open versus open, new versus new). It MUST NOT include any job description text, individual job rows, personal data, or employer-identifying lists beyond what FR-39 allows. | P0 |
| FR-38 | The snapshot MUST suppress any cell with n<20 (threshold configurable, not lowerable below 20 without an explicit override that is recorded in the manifest), replacing it with a "suppressed" marker, and MUST apply complementary suppression where a total would allow reversing a suppressed cell. Percentile and median figures MUST NOT be shown below the minimum sample. Amended 2026-12-12 (ADR-0008): there is no fixed total floor (`ODYSSEAN_SNAPSHOT_MIN_TOTAL` is deprecated and ignored); the email and LinkedIn text render the sections that clear this rule and the email names the ones left out, and publication is refused (exit 3) only when no section clears it. | P0 |
| FR-39 | The snapshot MUST include source attribution for every source that contributed (text from `SourcePolicy.attribution`), a statement that the snapshot is a non-commercial publication whenever any `aggregate_noncommercial` source is used, and a methodology note stating the source mix, date range, deduplication, and suppression rule. Top-hiring-company lists MAY appear only as counts of postings by company for companies at or above the threshold. | P0 |
| FR-40 | The snapshot builder MUST gate every source on `SourcePolicy.publication`: `aggregate_ok` is always eligible; `aggregate_noncommercial` is eligible only when configuration sets `snapshot.use = noncommercial` (env `ODYSSEAN_SNAPSHOT_USE`; no default, so the gate fails closed); `never` is never eligible. Rows from ineligible sources MUST be excluded and listed in the manifest with the reason, and a source with an empty attribution MUST be excluded. If a run explicitly requests (`--sources`) an ineligible source it MUST exit with code 3 and write nothing. The manifest MUST record the `use` value. | P0 |
| FR-41 | The snapshot MUST produce: (a) an HTML plus plain-text email, (b) chart PNGs sized for LinkedIn carousel use with labelled axes, n and source footer, and (c) a LinkedIn-ready summary text file under a configured character limit. Email delivery MUST be via SMTP or Resend configured by environment, and `snapshot send` MUST default to dry-run. | P0 |
| FR-42 | The snapshot MUST pass a validation gate before any output is written: no NaN/inf in chart inputs, no label collisions or empty cards (ported from v0.x), salary weekly-versus-rolling divergence flagged above a configurable threshold, and failure of any check MUST stop publication and return a non-zero exit. | P1 |
| FR-43 | The snapshot SHOULD write a manifest (JSON) with data cut-off, `use` setting, input row counts per source (included and excluded, with reasons), parameter values, code version, and content hash, so a published number can be reproduced. | P1 |
| FR-44 | The snapshot SHOULD report per-source series next to the combined series and state the source mix, so that source bias is visible (R-04 executive summary item 8). A fixed-source-weight index and trend tests are left to a later EXP. | P1 |
| FR-45 | The system SHOULD ship a Dockerfile and a scheduler-agnostic entry command so the snapshot can run as a weekly cron job on Railway or any host. | P1 |
| **Configuration and LLM** | | |
| FR-46 | All configuration MUST come from environment variables or a `.env` file via pydantic-settings, with `.env.example` kept current. `odyssean config show` MUST print the effective configuration with secrets redacted. | P0 |
| FR-47 | The system MUST define a provider-agnostic `LLMClient` protocol with a no-op implementation, per-run token and cost accounting, and a hard per-run cap. No P0 pipeline stage may require an LLM; any stage that can use one MUST have a deterministic path. No adapter that sends data to a third-party provider may be selected by default (decision D2; CV-specific rules land in SPEC-002). | P0 |

Count: 47 functional requirements (P0: 32, P1: 13, P2: 2).

## 6. Acceptance criteria
- AC-1 (FR-1): Given a valid `RawPosting` fixture from each shipped connector, When the normaliser runs, Then each produces a `Job` with `schema_version` set and all required fields present.
- AC-2 (FR-2): Given a posting with an empty title, an unparseable date and a missing company, When normalised, Then no `Job` row is written, three reject rows exist with distinct reasons, and the run report counts them.
- AC-3 (FR-3): Given a connector whose source returns HTTP 503, When it runs, Then it raises `SourceUnavailable` (not a bare exception), and the run report shows that source as failed with the error type.
- AC-4 (FR-4): Given a connector class missing `tos_url` or with `tos_reviewed_on` in the future, When registering, Then registration fails with a message naming the missing or invalid field.
- AC-5 (FR-5): Given tier `avoid` entries in the policy catalogue (for example `linkedin`), When the user runs `sources enable linkedin`, Then the command exits non-zero with the stated reason; and Given a clean install, When `sources list` runs, Then `default_on` sources show enabled, `opt_in` show disabled, `avoid` show blocked.
- AC-6 (FR-6): Given recorded Greenhouse, Lever and Ashby responses (including salary and workplace fields where the vendor provides them), When each connector runs against a mocked server, Then the postings map to `RawPosting` with those fields preserved and pagination followed to the end.
- AC-7 (FR-7): Given recorded SmartRecruiters, Workable and Personio responses (Personio XML), When each connector runs, Then postings are parsed with title, location, department and URL; absent salary is `None`, not zero.
- AC-8 (FR-8): Given an employer CSV with three rows and one duplicate slug, When `employers import` runs, Then two employers are stored, the duplicate is reported, and ATS connectors only fetch boards of `active` employers.
- AC-9 (FR-9): Given a recorded sponsor-register CSV, When the connector runs twice within the cache window, Then the second run makes no network request and the sponsor table row count is unchanged; and Given the page layout changes so no CSV link is found, Then the run reports `ParseError` and the previous table is kept.
- AC-10 (FR-10): Given a recorded HN thread containing an email address and a poster handle, When ingested, Then neither appears anywhere in the raw or clean tables.
- AC-11 (FR-11): Given the DWP connector enabled with a fixture HTML page, When it runs, Then it makes requests no faster than its declared rate and its policy has `publication=aggregate_noncommercial` with a non-empty attribution.
- AC-12 (FR-12): Given a fresh install, When `reference status` runs, Then ESCO and O*NET versions and attribution strings are shown, and the snapshot footer contains them when skills are used.
- AC-13 (FR-13): Given no Adzuna key set, When `ingest run` executes, Then Adzuna is `skipped (not configured)` and no request is sent; and Given a key and `sources enable adzuna`, Then it runs and its policy `publication` is `aggregate_noncommercial`.
- AC-14 (FR-14): Given a mocked server returning 429 with `Retry-After: 2`, When a connector fetches, Then the client waits at least 2 seconds, retries, and sends no more than `rate_limit` requests per minute; and Given a robots.txt that disallows an HTML path, Then that fetch is not made and the source reports `PolicyViolation`.
- AC-15 (FR-15): Given a corpus of synthetic postings containing emails (including obfuscated forms like "name [at] domain dot com"), UK phone formats, LinkedIn profile URLs, and recruiter names in contact fields, When ingested, Then none are present in raw or clean data, measured as 100% on the synthetic corpus, and the strip step makes no network call.
- AC-16 (FR-16): Given a description of 20,000 characters of HTML, When normalised, Then output is plain text, capped at the configured length, `truncated=true`, and "Ltd", "Limited" and "PLC" variants of one company map to one normalised name.
- AC-17 (FR-17): Given the same posting fetched on two runs, When processed, Then one `Job` exists, `first_seen_at` is the first run and `last_seen_at` the second.
- AC-18 (FR-18): Given two postings by one company with the same body but reworded titles, When fuzzy dedup runs, Then they share one `dedup_cluster_id`; and Given two postings by one company with different bodies, Then they do not. Parameters are read from configuration.
- AC-19 (FR-19): Given a merged cluster, When `dedup explain <job_id>` runs, Then it prints the rule, similarity score and member ids; and When dedup is re-run from clean, Then no network calls occur and results match.
- AC-20 (FR-20): Given a posting from a company on the agency alias list, When enriched, Then `is_agency=true` and it is not merged with a different-company posting.
- AC-21 (FR-21): Given titles "Senior Machine Learning Engineer" and "Office Manager", When classified, Then the first maps to `ml_engineer` and the second to `other`.
- AC-22 (FR-22): Given titles "Junior Data Scientist", "Staff ML Engineer", "Head of AI", and no cue, When classified, Then results are junior, lead_plus, lead_plus and unknown.
- AC-23 (FR-23): Given "GBP 400-500 per day", "50-60k", "30 per hour" and a posting with no pay, When processed, Then annual GBP ranges are derived with the configured conversion constants, originals are kept, `salary_source` is set, and the no-pay posting has `salary_source=none` and null annual values.
- AC-24 (FR-24): Given Lever `workplaceType=remote` and text saying "office-based", When enriched, Then `work_model=remote` (structured wins) and the conflict is logged in provenance.
- AC-25 (FR-25): Given a posting from "Acme Analytics Limited" and a register containing "ACME ANALYTICS LTD", When enriched, Then `employer_is_licensed_sponsor=true` with `match_method` and score recorded; and a posting saying "no visa sponsorship" from a licensed sponsor yields `offers_sponsorship=false`, with the two fields independent.
- AC-26 (FR-26): Given a description mentioning "PyTorch" and "LangGraph", When skills are extracted, Then both appear as canonical labels (LangGraph through the curated alias list), each with its matched alias.
- AC-27 (FR-27): Given any enriched job, When the row is read, Then it has `enrichment_version` and a provenance entry for each enriched field.
- AC-28 (FR-28): Given a completed run, When the data directory is inspected, Then raw, clean and curated tables all exist, and deleting curated and re-running `process` rebuilds it identically.
- AC-29 (FR-29): Given the same test suite run against SQLite and a Postgres test container, When executed, Then all storage tests pass on both; and `db migrate` on an empty database creates the current schema, and re-running it is a no-op.
- AC-30 (FR-30): Given raw data from a previous run and the network disabled, When `process --from raw` runs, Then clean and curated layers are rebuilt and no connector is called.
- AC-31 (FR-31): Given a complete fetch of a source that no longer lists a previously seen job, When processed, Then that job gets `closed_at`; and Given a failed or partial fetch, Then no job is closed.
- AC-32 (FR-32): Given a clean environment, When `odyssean --help` and each subcommand with `--help` run, Then each exits 0 with help text; and `snapshot send` with no flag sends nothing and prints what it would send.
- AC-33 (FR-33): Given a run where one source fails and one is skipped, When the run ends, Then the exit code is 0 for degraded (configurable), the JSON report lists both with reasons, and the human summary names them first.
- AC-34 (FR-34): Given the baseline configuration and a pinned golden set, When `metrics baseline` runs twice with the same seed, Then both reports contain every metric listed in FR-34 and the numbers are identical; each metric names its dataset snapshot ID.
- AC-35 (FR-35): Given a golden-set file in `docs/evals/`, When loaded, Then it validates against the documented schema (including `label_quality: silver_ai|synthetic_known`, labeller and adjudicator model ids, kappa and PABAK), a `sanity/` subset exists per stage set with `label_quality: synthetic_known`, and a check test fails if any file matches the PII patterns of FR-15 or lacks a `provenance: synthetic|public` field.
- AC-36 (FR-36): Given default configuration, When the pipeline runs, Then no tailoring module is imported (asserted in a test) and no CV path is read; and Given `features.cv_tailoring=true`, Then the CLI exits with "not implemented in this version".
- AC-37 (FR-37): Given a curated dataset, When `snapshot build` runs, Then output files contain no job description text and no row-level job data (asserted by searching outputs for any description substring and for any job id), and aggregates reconcile to the dataset totals.
- AC-38 (FR-38): Given a category with 19 postings and another with 20, When built, Then the first shows "suppressed" and the second shows its value; and Given a total and all-but-one sub-cells visible, Then complementary suppression hides a second cell so the suppressed one cannot be derived; and `--min-cell 5` is rejected without the override flag.
- AC-39 (FR-39): Given a snapshot using Greenhouse and the sponsor register, When built, Then the email and charts carry the attribution strings of both and a methodology note listing source mix and date range; Given an `aggregate_noncommercial` source is included, Then the non-commercial statement is present; and a company with 12 postings is not listed.
- AC-40 (FR-40): Given an Adzuna-sourced job (`aggregate_noncommercial`) in the database and `snapshot.use` unset, When the snapshot is built, Then Adzuna rows are excluded and listed with the reason in the manifest; Given `snapshot.use=noncommercial`, Then Adzuna rows are included, attributed, shown per source (FR-44), and the manifest records `use`; Given a source with `publication=never` and `--sources` naming it, Then the command exits 3 and writes nothing; and Given a source with an empty attribution, Then it is excluded with the reason.
- AC-41a (FR-41, FR-37, FR-38; added 2026-12-21 at the maintainer's request for a fuller email): Given a built snapshot, Then the email lists each breakdown largest first with suppressed cells named last, shows up to ten skills, states the pay figure for the week and for the trailing window with the share of postings that state pay, gives pay by role, by seniority, by location and by work model (one dimension at a time, each group under the minimum, and a second group withheld when one alone is under it), and lists the employers with the most open roles (only those at or above the minimum, agencies left out). The LinkedIn text keeps five lines a list and leaves out the pay cuts by seniority, location and work model and the employer list.
- AC-41 (FR-41): Given a built snapshot, When outputs are listed, Then there is an HTML and a text email body, one PNG per chart at the configured size, and a LinkedIn text file at or below the character limit; `snapshot send --dry-run` prints the recipient (masked) and sends nothing; a real send requires the explicit flag and configured credentials.
- AC-42 (FR-42): Given chart input containing NaN or a weekly median differing from the rolling median by more than the threshold, When validation runs, Then the build stops with non-zero exit and names the failing check, and no output files are left behind.
- AC-43 (FR-43): Given a build, When the manifest is read, Then it holds cut-off date, `use`, per-source row counts (included and excluded with reasons), parameters, code version and content hash, and re-running on the same data produces the same hash.
- AC-44 (FR-44): Given two sources with different salary medians, When built, Then the output shows each source's figure, its n, and the combined figure with the source mix.
- AC-45 (FR-45): Given the Docker image built from the repo, When `docker run ... odyssean run --weekly --dry-run` is executed with SQLite and no keys, Then it exits 0 and produces a run report.
- AC-46 (FR-46): Given a `.env` with a secret value, When `config show` runs, Then the secret appears as `***`, and a test asserts that every setting read by code is documented in `.env.example`.
- AC-47 (FR-47): Given no LLM key, When `odyssean run` executes, Then it succeeds with `llm_calls=0`; and Given an LLM-using stage and a cap of 5 calls, When 10 would be needed, Then it stops at 5, falls back to the deterministic path, and records the cap hit in the run report.

## 7. Non-functional requirements
| ID | Category | Requirement |
|---|---|---|
| NFR-1 | Performance | On a reference laptop (4 cores, 16 GB, SQLite), ingesting 300 employer boards (about 20,000 postings) MUST complete in under 30 minutes wall time at declared rate limits; normalise + dedup + enrich of 50,000 postings MUST complete in under 10 minutes; `snapshot build` on 100,000 jobs MUST complete in under 2 minutes. Targets are provisional until EXP-001 measures a baseline; harness reports reprocess time and query p95 (FR-34). |
| NFR-2 | Security / privacy | PII is stripped before the first write (FR-15) and no PII is logged. Postings, pages and any future CV are treated as untrusted input: no `eval`, HTML never rendered unescaped, parsers are size-bounded. Secrets only in env; gitleaks and pip-audit pass. Dependencies are Apache-2.0-compatible (no GPL/AGPL, no CC BY-NC data). The data directory is user-local; raw payloads are kept for a configurable retention period (default 90 days), then deleted. Update docs/THREAT_MODEL.md for the new trust boundaries (external fetchers, SMTP, DB). |
| NFR-3 | Reliability | Per-source failure isolation: one failing connector MUST NOT stop others, and failure MUST be reported, never silent. Transient errors retry with exponential backoff and jitter (default 3 attempts), honouring `Retry-After`. Rate limits are respected per connector; a circuit breaker stops a source after N consecutive failures within a run. A partial fetch MUST NOT close jobs (FR-31). Runs are idempotent: re-running does not duplicate data. A crash mid-run leaves the database consistent (transactional per stage). |
| NFR-4 | Observability | Structured JSON logs with `run_id` and `source` fields on every line; per-stage counters and timings; run report (FR-33); a non-zero exit code for hard failures. No secrets or PII in logs. |
| NFR-5 | Cost | Default configuration makes zero LLM calls and needs zero paid keys. Where an LLM is optionally enabled, `llm.max_cost_usd_per_run` (default 1.00 USD) and `llm.max_calls_per_run` are hard caps, and a prescreen or deterministic path runs first. The weekly snapshot job runs on the cheapest Railway tier; infra cost is recorded in the metrics harness as cost per 1k jobs. |
| NFR-6 | Portability | Runs on Linux, macOS and Windows with Python 3.12 and `uv sync`, with SQLite and no server. Heavy ML dependencies are optional extras and not required for any P0 requirement. Postgres is optional. |
| NFR-7 | Maintainability | `mypy --strict` and ruff clean; 80% coverage overall and 90% on changed lines; functions about 40 lines or fewer; no network in CI by default (recorded, sanitised fixtures). |
| NFR-8 | Compliance | `tos_reviewed_on` older than 92 days produces a warning in the run report and `sources list`, and the snapshot build exits non-zero if any source it would publish is overdue (override flag recorded in the manifest); the repo documents the quarterly review procedure. This is the main mitigation for the D1 residual risk that provider terms change. |

## 8. Interfaces and data

### 8.1 Canonical Job schema (schema_version 1)
| Field | Type | Required | Notes |
|---|---|---|---|
| `job_id` | str (UUID/ULID) | yes | Internal, stable |
| `source` | str | yes | Connector id |
| `source_job_id` | str | yes | Unique with `source` |
| `source_url` | HttpUrl | yes | Link to the posting |
| `apply_url` | HttpUrl or null | no | Public apply form if different |
| `title` | str | yes | Raw title, whitespace normalised |
| `company_name` | str | yes | As posted |
| `company_norm` | str | yes | Normalised key (FR-16) |
| `employer_id` | str or null | no | Link to employer registry |
| `location_raw` | str | yes | |
| `city`, `region`, `country` | str or null | no | Country defaults from source where explicit |
| `work_model` | enum remote/hybrid/onsite/unknown | yes | FR-24 |
| `employment_type` | enum full_time/part_time/contract/internship/unknown | yes | |
| `description_text` | str | yes | Cleaned, PII-stripped, capped; never published |
| `truncated` | bool | yes | |
| `description_hash` | str | yes | For dedup and change detection |
| `salary_min`, `salary_max` | decimal or null | no | As posted |
| `salary_currency` | ISO 4217 or null | no | |
| `salary_period` | enum year/day/hour/month/unknown | no | |
| `salary_annual_gbp_min`, `salary_annual_gbp_max` | decimal or null | no | Derived (FR-23) |
| `salary_source` | enum structured/text/none | yes | |
| `posted_at` | datetime (UTC) or null | no | |
| `first_seen_at`, `last_seen_at` | datetime (UTC) | yes | |
| `closed_at` | datetime (UTC) or null | no | FR-31 |
| `role_family` | enum | yes | FR-21 |
| `seniority` | enum | yes | FR-22 |
| `skills` | list of {label, alias, esco_uri or null} | no | FR-26 |
| `employer_is_licensed_sponsor` | bool or null | no | FR-25 |
| `offers_sponsorship`, `citizens_only` | bool or null | no | Text signals only |
| `is_agency` | bool | no | FR-20 |
| `dedup_cluster_id` | str | yes | Own id if unique |
| `is_canonical` | bool | yes | One per cluster |
| `enrichment_version`, `provenance` | str, dict | yes | FR-27 |
| `pii_stripped` | bool | yes | Must be true to persist |
| `schema_version` | int | yes | |

Port notes: v0.x `RawJob` capped description at 8,000 characters and keyed dedup on `title|company|location`; both become configuration. Personal-fit fields (match scores, CV variant, tailoring) are not in this schema. `company_stage` and `is_startup` are dropped from the baseline (low-quality regex signals) and can return through an EXP.

### 8.2 Connector interface and source-policy metadata
```python
class SourceTier(StrEnum):
    DEFAULT_ON = "default_on"
    OPT_IN = "opt_in"
    AVOID = "avoid"

class Publication(StrEnum):
    AGGREGATE_OK = "aggregate_ok"                      # always eligible for the snapshot
    AGGREGATE_NONCOMMERCIAL = "aggregate_noncommercial"  # eligible only if snapshot.use = noncommercial
    NEVER = "never"                                    # never published, even in aggregate

class RateLimit(BaseModel):
    requests_per_minute: PositiveInt
    burst: PositiveInt = 1
    daily_quota: PositiveInt | None = None

class SourcePolicy(BaseModel):
    source_id: str
    display_name: str
    tier: SourceTier
    tos_url: HttpUrl
    tos_reviewed_on: date            # not in the future
    rate_limit: RateLimit
    publication: Publication         # may and when may the snapshot use this source?
    attribution: str                 # text required wherever the source is cited; non-empty unless publication is NEVER
    requires_credentials: list[str] = []   # env var names
    checks_robots_txt: bool          # true for HTML/RSS sources
    personal_use_only: bool = False
    notes: str = ""

class Connector(Protocol):
    policy: SourcePolicy
    async def fetch(self, ctx: FetchContext) -> AsyncIterator[RawPosting]: ...
```
`FetchContext` carries the shared HTTP client (FR-14), the run id, the employer list slice, caps, and a stats object the connector updates. Connectors raise the typed errors in FR-3 and never catch broad exceptions. Policy values for the shipped connectors live in code next to each connector; the policy catalogue also holds policy-only entries for `avoid` sources.

Initial policy assignments (decision D1, to be confirmed by the quarterly review, NFR-8): ATS feeds, sponsor register, ONS and Companies House `aggregate_ok`; Adzuna, Reed, DWP Work Hub, HN, The Muse and the search-proxy connectors `aggregate_noncommercial`; JobSpy and Lightcast `never` (JobSpy scrapes boards directly and Lightcast data is licence-restricted; both are the author's conservative inference). The snapshot is non-commercial (the maintainer's personal LinkedIn posts and email, no revenue); `snapshot.use = noncommercial` is the operator's assertion of that and is recorded in every manifest. Residual risk (provider terms can change and no provider has confirmed this reading in writing) is recorded in ADR-0002.

### 8.3 CLI commands (Typer; entry point `odyssean`)
| Command | Purpose |
|---|---|
| `odyssean db init` / `db migrate` | Create or upgrade the schema |
| `odyssean sources list` | Tier, enabled state, ToS review age, rate limit, publication policy |
| `odyssean sources enable <id>` / `disable <id>` | Opt-in management (refuses `avoid`) |
| `odyssean sources check [<id>]` | Fetch a tiny sample and report health (no storage) |
| `odyssean employers add` / `import <csv>` / `list` | Employer registry |
| `odyssean ingest [--source ID ...] [--dry-run]` | Fetch to raw (PII stripped) |
| `odyssean process [--from raw\|clean]` | Normalise, dedup, enrich |
| `odyssean run [--weekly] [--dry-run]` | ingest + process (+ snapshot with `--weekly`) |
| `odyssean dedup explain <job_id>` | Show merge evidence |
| `odyssean snapshot build [--week YYYY-Www] [--out DIR]` | Build email, PNGs, LinkedIn text, manifest |
| `odyssean snapshot send [--confirm]` | Send email; dry-run unless `--confirm` |
| `odyssean metrics baseline [--golden DIR] [--seed N]` | Baseline harness (FR-34) |
| `odyssean report last` | Print the latest run report |
| `odyssean reference status` | ESCO/O*NET/ONS versions and attribution |
| `odyssean config show` | Effective configuration, secrets redacted |

Exit codes: 0 success or degraded (configurable to fail), 1 hard failure, 2 usage error, 3 policy refusal (ineligible source for the snapshot, avoid-tier enable, validation gate).

## 9. Edge cases and failure modes
- Source returns 200 with an empty list because the employer board slug is wrong or the board is closed: report as `ok, 0 jobs, suspicious` when the previous run had jobs; do not close jobs on an empty result without a sanity check (more than 50% drop requires a confirmed second sighting).
- Pagination ends early or totals are unreliable (Workday, per R-03): treat as partial; do not close jobs.
- Recruitee token requirement from 10 Feb 2027: connector is opt-in and reports a clear auth error rather than treating 401 as empty.
- Duplicate across boards where the same company posts via an agency: not merged in the baseline (FR-20 flags it).
- Salary shown as a single figure, as a range with different periods, or "competitive": handled by FR-23 rules; "competitive" yields `none`.
- Non-UK or ambiguous locations ("Remote, EU", "London, Ontario"): `country` is set from structured data when available; non-UK jobs are stored but excluded from the UK snapshot with the exclusion counted.
- Non-English postings (Personio defaults to German): stored with a detected-language field; English-only enrichment rules skip them and the completeness metric records it.
- Clock and timezone: all stored times are UTC; the week boundary is ISO week, Monday 00:00 UTC.
- Stripping removes too much (company name that looks like a person): strip operates on fields and patterns, never on `company_name`; a test covers this.
- Sponsor register page layout change or very large file: parse failure keeps the previous table and warns.
- Prompt injection in a posting: no LLM is used in the P0 path; any future LLM stage must treat text as untrusted (CLAUDE.md).
- Snapshot week with fewer jobs than the minimum: build proceeds, suppresses cells, and the headline states the low sample instead of failing. Amended 2026-12-12 (ADR-0008): the fixed floor (default 200) is removed; it refuses to publish (exit 3) only when no section clears the cell rule.
- SMTP failure: snapshot files are kept, send exits non-zero, nothing is retried silently.
- Disk full or DB locked (SQLite): transaction rolls back; error reported with the stage.

## 10. Assumptions
1. The ATS public endpoints named in R-03 continue to work unauthenticated, and aggregate publication of their data is acceptable with attribution. R-03 found no separate developer ToS for Greenhouse and Ashby (a gap), and Lever's docs say postings may be scraped. This is an assumption to confirm.
2. Python 3.12, uv, SQLAlchemy 2, Typer per ADR-0001 (Accepted). If the ADR changes, requirements FR-29 and FR-32 keep their behaviour.
3. The weekly snapshot continues to target UK/London AI/ML roles; the role-family taxonomy in FR-21 is adequate for that.
4. Initial `publication` values in section 8.2 follow decision D1 for sources that are publicly documented as personal or non-commercial use; `never` is used when unsure about a source that is not covered by D1. The non-commercial reading has not been confirmed in writing by any provider.
5. Numeric targets in NFR-1 are provisional and will be replaced by measured baselines from EXP-001. The 30/10/2 minute figures and the 200-job floor are my estimates, not measurements.
6. The employer seed list (FR-8) will be built from public ATS board slugs, no personal data. Its size and origin are decided in PLAN-001.
7. Raw retention default of 90 days is a privacy-minimising guess, not a legal requirement.
8. The old repo's data (database, CVs, skill inventory, master CVs) is not imported. Historical postings from the old DB are not carried over unless the maintainer decides otherwise (section 11).
9. The v0.x rule-based role classifier, salary parser, sponsorship regexes, MinHash dedup and snapshot validation logic are ported as code reading, with fresh tests and no copied personal data or fixtures.
10. One maintainer and one Postgres instance run the weekly job; no concurrent runs (a run lock is acceptable).
11. (D3) `ats-scrapers` 0.4.0 (MIT) is used behind the `Connector` interface for the default-on ATS connectors; its behaviour was verified from metadata and source reading only, not by running it (ADR-0003). AC-6 and AC-7 contract tests on our own recorded fixtures are the real check.
12. (D4) No human labels exist anywhere in this project. Silver (AI-labelled) sets measure agreement with LLM labellers, not truth; the synthetic sanity subsets are the only ground-truth anchor, and reports must say so.

## 11. Open questions
1. **Snapshot and LinkedIn ToS.** RESOLVED 2026-12-12 (D1, ADR-0002): the snapshot is non-commercial (personal LinkedIn posts and email, no revenue), so all sources are used in aggregate only with per-source attribution, gated by `publication` and `snapshot.use`. Residual risk accepted: no written confirmation from Adzuna or DWP; terms can change; quarterly review (NFR-8); legal review before M7 is deferred, not dropped.
2. Do the Greenhouse, Ashby, SmartRecruiters, Workable and Personio terms allow aggregate publication? R-03 found gaps. Who contacts them, and do we wait?
3. HN comment data in aggregates. RESOLVED 2026-12-12 (D1): included as `aggregate_noncommercial`, aggregates only, after FR-15 stripping (no emails, handles or names stored).
4. Should history from the old Railway database be imported to keep week-over-week deltas continuous? Under D1 the Adzuna/Reed rows are eligible when `use: noncommercial`; the remaining question is data quality and PII in old rows. Still open for the maintainer; default is not to import.
5. What is the ONS licence for the weekly advert indices and VACS02 in this use (OGL assumed, not re-verified)?
6. Final project name (CLAUDE.md says to decide before first public push); it affects package, CLI and Docker names.
7. How big should the default employer seed list be, and where is the legal line on shipping it (company slugs only)?
8. Should hard-fail exit on any failed source be the default for the weekly job (stricter) or only on all-failed (current proposal)?
9. Does the maintainer want email only to themselves in shadow mode, and who else receives the final snapshot?

## 12. Rollout and rollback
**Rollout (aligned to ROADMAP M2-M4):**
1. M0/M1: harness and baseline (EXP-001) first; baseline report is the reference for every later change.
2. M2: implement connectors, storage and the process stages behind the CLI. Release as v0.1 pre-release on the repository, local use only.
3. M4 shadow phase: deploy the new snapshot as a second Railway service with its own Postgres, scheduled the same day as the old job. It emails only the maintainer and posts nothing. The old Railway job in the old repo is untouched and keeps running.
4. Definition of a clean weekly run: exit code 0, no validation-gate failure, run report shows every default-on source in the snapshot allowlist ok (or degraded with a documented reason), all FR-38/FR-40 checks passed, manifest produced, and maintainer reviews the output against the old snapshot and explains differences.
5. Cutover: after two consecutive clean weekly runs, switch the maintainer's distribution (email and LinkedIn draft) to the new job, disable the old cron, and keep the old service paused (not deleted) for four weeks.
6. Methodology note published with the first snapshot that uses the new job, including the source-mix change versus the old series (series break is disclosed, not hidden).

**Rollback:** the new job is additive and uses its own database. To roll back, disable the new cron and re-enable the old one (the old repo and its Railway config are unchanged). No migration touches the old database. Within the new job, `db migrate` is forward-only with a documented restore from backup; the weekly job takes a database snapshot before migrating. Feature flags default off. A published snapshot error is handled by a correction note and re-run from the manifest.

## 13. Traceability
| Requirement | Acceptance criteria | Tests | Status |
|---|---|---|---|
| FR-1 | AC-1 | tests/unit/test_job_schema.py::test_job_from_each_connector_fixture | Implemented |
| FR-2 | AC-2 | tests/unit/test_normalise.py::test_invalid_records_go_to_rejects | Implemented |
| FR-3 | AC-3 | tests/unit/connectors/test_errors.py::test_503_raises_source_unavailable | Implemented |
| FR-4 | AC-4 | tests/unit/test_source_policy.py::test_registration_requires_valid_policy | Implemented |
| FR-5 | AC-5 | tests/unit/test_registry.py::test_avoid_tier_cannot_be_enabled; tests/unit/test_cli_sources.py::test_sources_list_tiers | Implemented |
| FR-6 | AC-6 | tests/unit/connectors/test_greenhouse.py, test_lever.py, test_ashby.py | Implemented |
| FR-7 | AC-7 | tests/unit/connectors/test_smartrecruiters.py, test_workable.py, test_personio.py | Implemented |
| FR-8 | AC-8 | tests/unit/test_employers.py::test_import_dedups_and_active_filter | Implemented |
| FR-9 | AC-9 | tests/unit/connectors/test_sponsor_register.py::test_cache_and_layout_change | Implemented |
| FR-10 | AC-10 | tests/unit/connectors/test_hn.py::test_emails_and_handles_stripped | Implemented |
| FR-11 | AC-11 | tests/unit/connectors/test_dwp.py::test_rate_and_publication_policy | Implemented |
| FR-12 | AC-12 | tests/unit/test_reference_data.py::test_attribution_present | Implemented |
| FR-13 | AC-13 | tests/unit/connectors/test_adzuna_reed.py::test_skipped_without_key | Implemented |
| FR-14 | AC-14 | tests/unit/test_http_client.py::test_retry_after_and_rate_limit; ::test_robots_disallow | Implemented |
| FR-15 | AC-15 | tests/unit/test_pii_strip.py (incl. hypothesis property tests); tests/integration/test_no_pii_in_storage.py | Implemented |
| FR-16 | AC-16 | tests/unit/test_normalise.py::test_html_cap_and_company_norm | Implemented |
| FR-17 | AC-17 | tests/integration/test_dedup_exact.py::test_repeat_sighting_updates_last_seen | Implemented |
| FR-18 | AC-18 | tests/unit/test_dedup_fuzzy.py::test_reworded_title_clusters; ::test_different_body_not_clustered | Implemented |
| FR-19 | AC-19 | tests/integration/test_dedup_explain.py | Implemented |
| FR-20 | AC-20 | tests/unit/test_agency_flag.py | Implemented |
| FR-21 | AC-21 | tests/unit/enrich/test_role_family.py | Implemented |
| FR-22 | AC-22 | tests/unit/enrich/test_seniority.py | Implemented |
| FR-23 | AC-23 | tests/unit/enrich/test_salary.py (incl. hypothesis) | Implemented |
| FR-24 | AC-24 | tests/unit/enrich/test_work_model.py::test_structured_beats_text | Implemented |
| FR-25 | AC-25 | tests/unit/enrich/test_sponsorship.py::test_register_join_independent_of_text | Implemented |
| FR-26 | AC-26 | tests/unit/enrich/test_skills.py | Implemented |
| FR-27 | AC-27 | tests/unit/enrich/test_provenance.py | Implemented |
| FR-28 | AC-28 | tests/integration/test_layers.py::test_rebuild_curated_identical | Implemented |
| FR-29 | AC-29 | tests/integration/test_storage_backends.py (SQLite, Postgres marker); tests/integration/test_migrations.py | Implemented |
| FR-30 | AC-30 | tests/integration/test_reprocess_offline.py | Implemented |
| FR-31 | AC-31 | tests/integration/test_lifecycle.py::test_partial_fetch_does_not_close | Implemented |
| FR-32 | AC-32 | tests/unit/test_cli.py::test_help_all_commands; ::test_send_defaults_to_dry_run | Implemented |
| FR-33 | AC-33 | tests/integration/test_run_report.py | Implemented |
| FR-34 | AC-34 | tests/eval/test_baseline_harness.py::test_all_metrics_and_determinism | Implemented |
| FR-35 | AC-35 | tests/eval/test_golden_set_hygiene.py; tests/eval/test_sanity_subsets_known_truth.py | Planned |
| FR-36 | AC-36 | tests/unit/test_feature_flags.py::test_tailoring_not_imported_by_default | Implemented |
| FR-37 | AC-37 | tests/integration/test_snapshot_aggregates_only.py | Implemented |
| FR-38 | AC-38 | tests/unit/snapshot/test_suppression.py (incl. hypothesis complementary suppression) | Implemented |
| FR-39 | AC-39 | tests/unit/snapshot/test_attribution_methodology.py | Implemented |
| FR-40 | AC-40 | tests/unit/snapshot/test_publication_gate.py (incl. `use` unset fails closed) | Implemented |
| FR-41 | AC-41, AC-41a | tests/integration/test_snapshot_outputs.py; tests/unit/test_email_send.py; tests/unit/snapshot/test_email_detail.py | Implemented |
| FR-42 | AC-42 | tests/unit/snapshot/test_validation_gate.py | Implemented |
| FR-43 | AC-43 | tests/integration/test_snapshot_manifest.py | Implemented |
| FR-44 | AC-44 | tests/unit/snapshot/test_per_source_series.py | Implemented |
| FR-45 | AC-45 | tests/e2e/test_docker_weekly_dry_run.py | Planned |
| FR-46 | AC-46 | tests/unit/test_settings.py::test_redaction; ::test_env_example_complete | Implemented |
| FR-47 | AC-47 | tests/unit/test_llm_protocol.py::test_noop_and_cost_cap | Implemented |
| NFR-1 | n/a | tests/eval/test_perf_budget.py (marker `perf`, report from EXP-001) | Planned |
| NFR-2 | AC-15 | tests/integration/test_no_pii_in_storage.py; CI gitleaks and pip-audit; licence check | Planned |
| NFR-3 | AC-3, AC-14, AC-31, AC-33 | tests/integration/test_failure_isolation.py::test_one_source_down | Planned |
| NFR-4 | AC-33 | tests/unit/test_logging.py::test_no_pii_or_secrets_in_logs | Planned |
| NFR-5 | AC-47 | tests/unit/test_llm_protocol.py | Planned |
| NFR-6 | AC-29, AC-45 | CI matrix (Linux, Windows, macOS) with SQLite and no keys | Planned |
| NFR-7 | n/a | CI: ruff, mypy --strict, coverage gate | Planned |
| NFR-8 | AC-4 | tests/unit/test_source_policy.py::test_stale_tos_review_warns | Planned |
