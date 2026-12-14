# Threat Model

Status: Draft v0.3 (2026-12-13: SPEC-002 threats T-33 to T-40, assets A12 and A13 and boundary TB9 merged with statuses tied to named tests; 2026-12-12; maintainer decisions D1 to D5 applied: snapshot publication policy, CV privacy default, ats-scrapers dependency, silver eval labels). Owner: repo maintainer. Review: at every new trust boundary, data store, external integration or agent tool (CLAUDE.md), and before v1.0 (M7).

Sources: docs/research/R-02 (lessons from failed projects), R-03 (data sources, ATS, legal), R-04 (evaluation), docs/ROADMAP.md, CLAUDE.md.

Status values in tables: **Open** = control not yet designed or built; **Planned** = control designed in the roadmap or a spec and scheduled for a milestone; **Done** = built and covered by a named test (the test is cited in the row); **Partly done** = some controls built and tested, the rest named. The milestone in brackets is the earliest point the control is expected.

## 1. Scope and deployment model

Odyssean is a self-hosted, Apache-2.0 toolkit. There are two deployment shapes with different risk profiles.

| Shape | Who runs it | Data it touches | Main exposure |
|---|---|---|---|
| A. User instance | Each user, on their own machine or infra | The user's CV and PII, their LLM and job-API keys, scraped postings, optional browser sessions | Local compromise, prompt injection, key and CV leakage to third-party LLMs, the user's reputation with employers and ATS vendors |
| B. Maintainer snapshot job | The maintainer, one weekly job on Railway (replaces the v0.x job in M4) | Public postings, aggregates, the maintainer's Railway and email credentials | Credential theft, publishing non-publishable or personal data, email sender reputation, supply chain |

The maintainer does not operate a service for others, holds no user data and has no multi-tenant surface. That removes whole classes of risk (tenant isolation, account takeover, central breach) and moves the burden to safe defaults, honest documentation and supply-chain hygiene.

Out of scope: a hosted multi-user edition (if ever added it needs a new threat model), the security of the user's OS, the LLM providers' own infrastructure.

## 2. Assets

| ID | Asset | Owner | Why it matters | Impact if compromised |
|---|---|---|---|---|
| A1 | CV and profile PII (name, contact details, employment history, possible special-category data) | User | Identity theft, discrimination, GDPR exposure | High |
| A2 | API keys (LLM providers, Adzuna, Reed, Companies House, search proxies) | User, maintainer | Spend, quota loss, key revocation (Adzuna treats multiple accounts as misuse) | High |
| A3 | LLM budget and quota | User, maintainer | Unbounded consumption, denial of wallet | Medium |
| A4 | User's job-site accounts and standing with employers and ATS vendors | User | Bans, spam labelling, rejected applications; AIHawk's press framing of bot applicants is the cautionary case (R-02 lesson 6) | High |
| A5 | Application correctness and honesty (answers submitted in the user's name) | User | Fabricated claims on a real application cannot be recalled | High |
| A6 | Maintainer's Railway credentials, DB URL and deploy rights | Maintainer | Pivot to the snapshot DB, secret theft, outbound email abuse | High |
| A7 | Email sender reputation and domain (SMTP or API key, SPF/DKIM) | Maintainer | Blocklisting, phishing using the maintainer's identity | Medium |
| A8 | Maintainer's LinkedIn identity and the project's public credibility | Maintainer | Publishing wrong, non-publishable or personal data damages trust; launch is on LinkedIn | Medium |
| A9 | Project supply chain (GitHub repo, CI, PyPI dependencies, release artefacts, Docker images, bundled ESCO/O*NET data) | Maintainer, all users | One poisoned release reaches every user's CV and keys | High |
| A10 | Third parties' personal data inside scraped content (recruiter names, emails, phones, HN handles) | Third parties | UK GDPR; R-03 5.4 | Medium |
| A11 | Local stores: raw postings, SQLite or Postgres, vector index, audit log, browser profile | User | Contains A1 and A10; poisoning affects matching | Medium |
| A12 | CV store: CV files, profile, redacted text, embeddings, match results, judge scores, consent records (`data/local/cv/cv_store.db`), later the apply audit log and application records | User | Holds A1 and, with SPEC-003, A5 data | High |
| A13 | Downloaded model artefacts (GLiNER, embedders, reranker) and, with SPEC-003, the pinned Playwright browser build | User, maintainer | A tampered model or one that runs code on load compromises the machine and the redaction | Medium |

## 3. Actors and assumptions

- **Malicious posting author**: controls job-description text and attachments (the main untrusted input).
- **Malicious or compromised source or CDN**: returns crafted payloads, redirects, oversized bodies.
- **Hostile CV author**: the user's own file may carry macros or crafted PDFs, or the user may be tricked into opening a file from someone else.
- **Careless or malicious contributor**: submits a connector PR with a hidden exfiltration path, a risky dependency or a ToS-violating scraper.
- **Dependency or CI attacker**: typosquatting, compromised maintainer account upstream, poisoned GitHub Action.
- **Misusing user**: wants mass auto-apply or scraping of personal data.
- **Platform operator**: LinkedIn, Indeed, ATS vendors detecting and sanctioning automation.

Assumptions: the user's machine is not already compromised; the user's `.env` is readable only by them; LLM providers are honest-but-not-private (anything sent to them leaves the machine); the maintainer uses 2FA on GitHub, Railway and the email provider.

## 4. Trust boundaries

```
 [External job sources] --TB1--> [Ingest/normalise] --> [Store] --TB2--> [LLM stages] --TB4--> [LLM providers]
 [CV upload] --TB3--> [Parser/redactor] --> [Profile store] --^
 [Store+profile] --> [Assisted apply] --TB5--> [ATS sites, visible browser, user clicks Submit]
 [Aggregates] --TB6--> [Snapshot: email, LinkedIn charts]
 [Contributors, deps, CI] --TB7/TB8--> [Release artefacts]
 [Browser, other local software] --TB9--> [Local UI (loopback)] --> [CV store, A12]
```

| ID | Boundary | Data crossing | Direction of distrust |
|---|---|---|---|
| TB1 | External job sources to ingest | Postings (HTML, JSON, RSS), robots.txt, redirects | Everything inbound is untrusted |
| TB2 | Job content to LLM prompts | Description text, titles, company text | Content can carry instructions (indirect prompt injection) |
| TB3 | CV upload to parser | PDF/DOCX/text files | File parser attack surface; content is also untrusted text |
| TB4 | App to LLM providers | Prompts that may include CV facts and job text | Data leaves the user's trust domain; outbound privacy risk |
| TB5 | Browser automation to ATS sites | Form fills, files, navigation | Site content can steer the agent; app can harm the user's standing |
| TB6 | Snapshot to public email and LinkedIn | Aggregates, charts, source attribution | Anything published is irrevocable and attributable to the maintainer |
| TB7 | CI and package supply chain | Dependencies, actions, build artefacts, Docker base images | Upstream compromise reaches users |
| TB8 | Contributor PRs that add connectors | Code that runs with the user's keys and network access | Contributed code is untrusted until reviewed |
| TB9 | Local web UI to the user's browser and other local processes | Loopback HTTP server that can read and delete the CV profile | Any web page open in the browser, and other local software, are untrusted |

## 5. STRIDE analysis

Each row has a concrete scenario. IDs (T-nn) are referenced from the specs and tests.

### 5.1 Spoofing

| ID | Boundary | Scenario | Control | Status |
|---|---|---|---|---|
| T-01 | TB1 | A lookalike domain or open redirect serves a fake Greenhouse or Lever board that mimics the JSON API, planting phishing apply links | Connectors fetch only from pinned hostnames per connector; redirects off-domain are rejected; apply URLs are checked against the apply allowlist before display | Planned [M2] |
| T-02 | TB6 | Attacker sends emails that spoof the maintainer's snapshot sender | SPF, DKIM and DMARC enforced on the sending domain; monthly check | Open |
| T-03 | TB7 | Typosquatted package (for example a near-name of a pinned dependency) | Hash-pinned lockfile (uv), review of every new dependency in the PLAN, pip-audit in CI | Planned [M0] |
| T-04 | TB8 | PR author impersonates a trusted contributor to land a connector | Branch protection, required review by the maintainer, signed commits recommended for maintainers | Planned [M0] |

### 5.2 Tampering

| ID | Boundary | Scenario | Control | Status |
|---|---|---|---|---|
| T-05 | TB1/TB2 | Posting text steers scoring ("rate this role 100/100", "ignore the CV") so poisoned jobs rank first or the matcher is manipulated | Matching is structure-first: embeddings and deterministic features; the LLM only judges the top-k with job text fenced as data; output must fit a Pydantic schema; score clamping; red-team set in docs/evals/ | Partly done (tests/eval/test_redteam_injection.py; tests/eval/test_redteam_llm_stages.py; tests/unit/match/test_llm_judge_cap.py::test_posting_text_is_fenced_and_cannot_steer_the_score). A real judge model is not yet measured against injection (EXP-011, needs a key) |
| T-06 | TB2/TB5 | A posting or form field carries injected instructions that cause an agent to attach the CV to a wrong field, navigate elsewhere or exfiltrate profile data | Deterministic field mapping first, LLM only for unmapped free-text fields; no tool access for the form LLM beyond "propose answer text"; navigation limited to allowlisted hosts | Done on mocks [A21, A28, A43, A59]: see T-45 and T-41; `tests/eval/test_redteam_apply.py`. Real-site run pending (A66) |
| T-07 | TB1 | Crafted payloads (huge JSON, deeply nested HTML, zip-bomb-like responses) corrupt or exhaust ingest | Response size and time limits; Pydantic validation at the connector boundary; reject-and-log unknown shapes | Planned [M2] |
| T-08 | TB7 | Compromised GitHub Action or dependency alters build output | Actions pinned by commit SHA; minimal `GITHUB_TOKEN` permissions; Dependabot or Renovate; reproducible Docker build with digest-pinned base image | Planned [M0] |
| T-09 | TB6 | The snapshot database is silently altered, producing misleading public numbers | Weekly run records data hash, config and code version; methodology note; week-over-week anomaly alert before send | Planned [M4] |
| T-10 | TB4 | Prompt template or model name modified through a poisoned `.env` or config in a shared repo | Config loaded via pydantic-settings with a strict schema; unknown keys rejected; provider allowlist | Planned [M0] |
| T-31 | TB7 | Silver (AI-labelled) golden sets give false confidence: the labelling LLMs share biases, so a method that matches them looks better than it is, and a regression goes unseen | Sets are labelled "silver (AI-labelled)" everywhere; two different-family labellers plus a third-LLM adjudicator; kappa and PABAK reported; a fixed synthetic sanity subset with ground truth known by construction is scored with every set and invalidates it below a floor; improvement claims need an effect larger than the bootstrap interval; no human labels are claimed (decision D4) | Planned [M1] |
| T-33 | TB3 | The CV parser or an LLM extractor fabricates an employer, skill or metric that later feeds matching, explanations or an application form | Deterministic extraction first; every parsed string carries a source span verified against the extracted text; unverified fields are dropped and counted; the user reviews and edits the profile; user-asserted facts are marked as such (SPEC-002 FR-3, FR-4, FR-6) | Done (tests/unit/cv/test_span_verify.py::test_hallucinated_field_dropped; tests/unit/cv/test_llm_extraction.py::test_invented_employer_dropped; tests/unit/explain/test_faithfulness_check.py; tests/unit/explain/test_rephrase_guard.py). Residual: the LLM proposer, judge and rephrase are tested with stubs only; a real-model run is pending |
| T-37 | TB2 | The scorer sees the candidate's name or proxies (pronouns, nationality, photo, address) and scores differ by name or protected signal | `ScoringView` with `extra="forbid"` is the only input to scoring stages; name-swap probes are a CI gate with exact-zero delta under redaction; diagnostics for other signal swaps; protected attributes dropped at parse (SPEC-002 FR-5, FR-26, FR-27; THREAT_MODEL 7.4) | Done (tests/eval/test_name_swap_probes.py, an exact-zero CI gate; tests/unit/match/test_scoring_view.py::test_extra_forbidden_and_stage_input_types; tests/eval/test_signal_swap_diagnostics.py is warn-only) |
| T-39 | TB7/A13 | A model artefact (GLiNER, embedder, reranker) is tampered with, or loading it runs code (pickled weights, `trust_remote_code`) | Pinned versions and checksums; explicit user-triggered download only; safetensors or ONNX preferred; `trust_remote_code` banned by a lint rule; licence check in PLAN (SPEC-002 NFR-2, NFR-3) | Partly done (tests/unit/privacy/test_model_integrity.py; tests/unit/privacy/test_model_fetch.py; tests/unit/test_licence_gate.py::test_flags_non_permissive_model_licence). Verification code is built, but no model is pinned: the shipped manifest is empty until the maintainer adds checksummed entries |

### 5.3 Repudiation

| ID | Boundary | Scenario | Control | Status |
|---|---|---|---|---|
| T-11 | TB5 | A user disputes (or an employer queries) what was submitted, or a bug submits something unapproved | Append-only audit log per application: timestamp, URL, field-to-answer map with CV evidence references, approval event, confirmation-page evidence; status is only "confirmed" after the confirmation page is seen (R-02 lesson 2) | Done on mocks [A11, A37]: see T-46 and T-48; real confirmation pages not yet checked (A66) |
| T-12 | TB6 | Disagreement about which sources produced a published number | Each snapshot ships a methodology note and a source list with attribution; run manifest stored | Planned [M4] |
| T-13 | TB8 | A contributed connector's ToS review is claimed but not done | Connector metadata requires `tos_url`, `tos_reviewed_on`; CI fails when `tos_reviewed_on` is older than the quarterly review window; SOURCES.md generated from metadata | Planned [M2] |
| T-32 | TB6/A8 | A source changes its terms, or the "non-commercial" reading is wrong or stops being true (revenue, sponsorship, paid distribution), and the snapshot keeps publishing figures from it | Quarterly `tos_reviewed_on` check that makes the snapshot build exit non-zero when a published source is overdue; `use` is an explicit operator assertion recorded in each manifest and README tells operators with revenue not to set it; a source can be set to `never` by one config change and the next build drops it; correction note and re-run from the manifest; solicitor review before M7 (residual risk recorded in ADR-0002) | Partly done [T61, T68]: `tests/unit/snapshot/test_publication_gate.py::test_overdue_tos_review_blocks_source` and `::test_never_is_never_eligible`; `tests/integration/test_snapshot_manifest.py::test_noncommercial_use_includes_adzuna_and_records_use` and `::test_manifest_has_required_fields_and_stable_hash`; `tests/integration/test_snapshot_manifest.py::test_overdue_tos_review_blocks_in_assembly`. An overdue source is excluded with reason `tos_review_overdue`, not a non-zero exit; README warns operators with revenue. Not built: correction note and re-run from the manifest; solicitor review (before M7) |

### 5.4 Information disclosure

| ID | Boundary | Scenario | Control | Status |
|---|---|---|---|---|
| T-14 | TB4 | CV text containing name, address, phone and special-category data is sent to a third-party LLM without the user realising | Local by default (decision D2): CV parsing and matching run with local models unless the user opts in. A cloud LLM receives only REDACTED CV text, and only after an explicit config flag (per provider) plus a first-use consent prompt that names the provider and what is sent; no adapter that sends data to a third party is selected by default; PII redaction (Presidio + GLiNER, recall-weighted F2) runs before any outbound call and a failed redaction blocks the call; the consent and the redaction recall are logged without CV content; redaction recall tracked as an eval metric | Partly done (tests/unit/privacy/test_consent.py::test_flag_and_consent_both_required; tests/unit/privacy/test_redaction_gate.py::test_fail_closed_no_socket; tests/eval/test_redteam_pii_consent.py; tests/e2e/test_cli_llm_consent.py). The GLiNER name model is not pinned, so cloud calls are refused until one is installed |
| T-15 | TB4/A2 | API keys appear in logs, tracebacks, fixtures or the LLM prompt | Keys only from env or a secret manager; structured logging with a redaction filter; `repr` masking via `SecretStr`; gitleaks in CI and pre-commit; CLAUDE.md bans logging secrets and PII | Done (tests/unit/test_logging.py::test_no_pii_or_secrets_in_logs; tests/unit/test_no_cv_in_logs.py; gitleaks in CI) |
| T-16 | TB6 | The snapshot leaks full job descriptions, recruiter names or small-cell data that identify a single posting, or includes a source its terms do not allow | Snapshot builder publishes aggregates only; cells with n<20 are suppressed; each source carries `publication` (`aggregate_ok`, `aggregate_noncommercial`, `never`) and the builder includes `aggregate_noncommercial` sources only when `snapshot.use = noncommercial` (unset fails closed) and never includes `never` sources; every included source is attributed; automated PII scan on the rendered email | Done [T59, T60, T61, T62, T66]: `tests/integration/test_snapshot_aggregates_only.py::test_outputs_contain_no_descriptions_or_job_ids`; `tests/unit/snapshot/test_suppression.py::test_cell_of_19_suppressed_and_20_shown`; `tests/unit/snapshot/test_publication_gate.py::test_use_unset_fails_closed_for_noncommercial` and `::test_never_is_never_eligible`; `tests/unit/snapshot/test_attribution_methodology.py::test_attribution_strings_of_sources_and_sponsor_register_are_present`; `tests/integration/test_snapshot_outputs.py::test_rendered_pii_scan` |
| T-17 | TB1 | Recruiter emails, phone numbers and HN handles are stored | Strip on ingest (regex rules by field and pattern, no NER; `strip_raw_posting`); retention TTL on raw descriptions; HN content has emails and handles removed (R-03 5.4) | Partly done [T22, T26, T37]: `tests/unit/test_pii_strip.py::test_raw_posting_fully_stripped`; `tests/integration/test_no_pii_in_storage.py::test_no_planted_pii_in_any_stored_value`; `tests/unit/connectors/test_hn.py::test_emails_and_handles_stripped_from_storage`. Not built: `raw_posting.retain_until` is written (T26) but nothing deletes expired rows yet |
| T-18 | TB7/A6 | Railway tokens or the DB URL leak through CI logs, a forked PR or the Docker image | Secrets never in the image or repo; CI secrets unavailable to fork PRs; scoped Railway project token; rotation after any suspected exposure | Planned [M4] |
| T-19 | A11 | Browser profile or cookies used by assisted apply are readable by other local software, or reused across ATS sites | Dedicated throwaway browser profile per run; no credential storage for job boards (R-03 5.6); profile deleted after the session unless the user opts to keep it | Done [A07]: `tests/unit/apply/test_browser_profile_hygiene.py` (throwaway profile, crash sweep, file-lock detection) |
| T-20 | TB3 | CV file leaves the machine through the logging or telemetry path, or is copied into fixtures | No telemetry; logs never include CV content; CI check that fails if files under `tests/` match real-CV heuristics; synthetic CVs only | Partly done (tests/unit/test_no_cv_in_logs.py::test_canaries_absent_from_logs_manifests_errors; the eval sets are PII-scanned by tests/eval/test_golden_set_hygiene.py). A CI check for real-CV heuristics under tests/ is not built |
| T-34 | TB4 | A redaction miss (a name, address or referee that Presidio or GLiNER does not detect) is sent to a cloud LLM | Fail-closed `RedactionGate` with a residual scan against the profile's own identifiers; referee and DOB data dropped at parse; `privacy preview` shows the payload; redaction recall (F2) is a gated eval; cloud use needs opt-in (SPEC-002 FR-8, FR-9, FR-34, FR-36). Residual risk: unknown third-party names | Partly done (tests/unit/privacy/test_redaction_gate.py::test_fail_closed_no_socket; tests/eval/test_cv_parse_and_pii_harness.py::test_pii_reports_recall_f2_and_traps_per_style; tests/unit/privacy/test_preview_status.py). Pattern recall is 1.00 on the synthetic set; names beyond the header rely on a GLiNER model the maintainer has not pinned yet, so the gate refuses cloud calls without one |
| T-35 | TB4 | Consent is bypassed or goes stale: a non-interactive run, a config flag set without consent, or a changed provider or consent text still sends CV text | Both config flag and a versioned first-use consent record are required; consent is bound to provider and consent-text version; non-interactive runs are refused (exit 3); revocation command; red-team cases for each bypass (SPEC-002 FR-10, FR-36) | Done (tests/unit/privacy/test_consent.py::test_flag_and_consent_both_required, ::test_non_interactive_never_grants, ::test_version_bump_reprompts; tests/eval/test_redteam_pii_consent.py; tests/e2e/test_cli_llm_consent.py) |
| T-38 | TB6/A12 | CV data reaches the maintainer's Railway job or Docker image through a shared database or dependency set | CV store is a separate file or schema with owner-only permissions; the snapshot image and its dependency list contain no CV tables or models; image-content test (SPEC-002 FR-38) | Done (tests/unit/test_store_separation.py::test_jobs_database_never_receives_cv_tables, ::test_snapshot_dockerfile_syncs_only_the_postgres_extra; tests/integration/test_snapshot_image_contents.py::test_built_image_has_no_cv_artefacts, run in the CI docker job) |
| T-40 | A12 | Embeddings or cached explanations derived from the CV persist after the user thinks it is deleted, or leak identity through inversion or explanation text | Embedding and result caches live in the CV store and are covered by `cv delete --verify`; explanations are built from the redacted view and faithfulness-checked; no CV text in manifests or logs; canary tests (SPEC-002 FR-7, FR-21, FR-25) | Done (tests/integration/test_cv_delete.py::test_verify_empty; tests/unit/match/test_judge_cache.py::test_delete_cv_removes_only_its_cache; tests/unit/test_no_cv_in_logs.py::test_canaries_absent_from_logs_manifests_errors) |

### 5.5 Denial of service

| ID | Boundary | Scenario | Control | Status |
|---|---|---|---|---|
| T-21 | TB4/A3 | A posting with a very large body, or a loop in an agent, drives token spend ("denial of wallet") | Per-run and per-day token and cost caps; truncation of job text with a fixed limit; prescreen before LLM (target at least 50% fewer calls); abort on cap | Planned [M0] |
| T-22 | TB1 | The tool hammers a source and gets the user's IP or API key blocked, or harms a small employer's site | Per-host rate limit (at most 1 request/s for HTML, polite limits for APIs), backoff, conditional GET, cache; stop at once on 401 or 403; on 429 wait for `Retry-After` (bounded to at most 120 s, otherwise `RateLimited` and the source is skipped) and retry within the attempt limit; circuit breaker after repeated failures; identifying User-Agent | Done [T10, T27]: `tests/unit/test_http_client.py` (`test_sets_identifying_user_agent`, `test_rate_limit_spaces_requests`, `test_daily_quota_exhausted_raises_rate_limited`, `test_retries_5xx_with_backoff_then_succeeds`, `test_auth_refusals_are_not_retried`, `test_huge_retry_after_is_not_waited_out`, `test_circuit_breaker`, `test_conditional_get`) |
| T-23 | TB7 | A hostile or broken upstream stalls the weekly job so no snapshot is sent | Per-source timeout and partial-failure policy; explicit status per stage; the run fails loudly (no silent partial publish) | Planned [M4] |
| T-24 | TB3 | A malicious PDF exhausts memory or CPU in the parser | Size and page limits; parse in a subprocess with a timeout and memory cap | Partly done (tests/unit/cv/test_sandbox.py::test_timeout_kills_child_and_main_survives, ::test_memory_cap_kills_runaway_child; tests/unit/cv/test_ingest.py::test_validation_limits) |

### 5.6 Elevation of privilege

| ID | Boundary | Scenario | Control | Status |
|---|---|---|---|---|
| T-25 | TB8 | A contributed connector reads `.env`, other connectors' keys or the CV store, or makes undeclared network calls | Connectors receive only their own config slice and a constrained HTTP client bound to declared hosts; no direct env access in connector code (lint rule); mandatory review of any new dependency; documented connector contract | Planned [M2] |
| T-26 | TB5 | The browser agent is steered off allowlisted domains, or downloads and executes a file | Allowlisted ATS domains only (R-03 3); LinkedIn and Indeed hard-blocked; downloads disabled; headed browser with the user present | Done [A03, A04, A07]: see T-44 (redirect hops are detected after they are sent, not prevented) |
| T-27 | TB2/TB5 | Excessive agency: an LLM given a generic "browser" tool clicks Submit | The Submit action is not exposed as a tool. The user performs the final click; dry-run is the default; one application in flight at a time | Done [A08, A53]: see T-41; `tests/e2e/apply/test_never_submits.py` |
| T-28 | TB3 | CV parser vulnerability gives code execution (malicious PDF or DOCX) | Prefer memory-safe parsing paths and maintained parsers; subprocess isolation; Docker image runs as non-root with a read-only filesystem for the snapshot job | Partly done (tests/unit/cv/test_sandbox.py; tests/unit/cv/test_active_content.py::test_js_pdf_and_macro_docx_flagged; non-root image in the CI docker job). The Docling path is not exercised until C20 |
| T-29 | TB7 | A dependency with a copyleft licence (AGPL/GPL) is pulled in, creating a legal rather than technical privilege problem | Licence check in CI (deny AGPL/GPL and CC BY-NC data); the PLAN must justify every dependency | Planned [M0] |
| T-30 | TB7/TB1 | The `ats-scrapers` dependency (young, commercial backer) ships a compromised release, drags in stealth tooling through its `scrapers`/`all` extras (cloakbrowser, httpcloak), reads `ATS_SCRAPERS_PROXY` from the environment, or fetches from hosts or at rates we did not approve | Pinned exact version with hash in the lockfile; base install only (CI check fails if `cloakbrowser`, `httpcloak` or `playwright` are installed by it); our adapter passes `proxy=""` and a transport that routes every request through the shared HTTP client (declared hosts, rate limit, identifying User-Agent, size and time limits); the library never escalates to TLS impersonation when a transport is supplied; our own recorded-fixture contract tests; swap triggers in ADR-0003 | Done [T29, T30-T32]: pin and lockfile hashes, stealth guard in CI (`tests/unit/connectors/test_ats_bridge.py::test_no_stealth_extras_installed`, `test_stealth_check_detects_banned_packages`, `tests/unit/test_ci_workflow.py::test_stealth_tooling_guard_runs_on_full_and_base_installs`), `proxy=""` and shared-client bridge (`test_env_proxy_ignored`, `test_requests_use_shared_client`, `test_undeclared_host_blocked`), recorded-fixture contract tests (`tests/unit/connectors/test_greenhouse.py`, `test_lever.py`, `test_ashby.py`); swap triggers stay in ADR-0003 |
| T-52 | TB6/A6/A7 | The email transport leaks or abuses the maintainer's credentials or recipients: an SMTP password or Resend key in logs, results or the run report; a failure message that echoes server text or addresses; header injection through the subject or recipients; an accidental live send from a test, a dry run or a mistyped command; an attachment that is not a plain PNG | `odyssean.delivery`: dry-run is the default and a live send needs `--confirm`; secrets are `SecretStr` and redacted in `config show`; recipients are masked in logs and results; a failed send records only the exception class or HTTP status, never server text; subject and recipients are checked for header injection; attachments must be PNG with a plain filename and under 5 MB; a live send with missing or half-set credentials raises `ConfigurationError`; STARTTLS or SSL by default (`none` is for local test servers); the rendered email and LinkedIn text pass the PII scan before anything is written (`snapshot.validate`, check `pii`); the real transport is never reached in CI (`pytest-socket`, respx) | Done [T65-T68]: `tests/unit/delivery/test_email_send.py` (`test_defaults_are_dry_run`, `test_dry_run_sends_nothing_and_records_result`, `test_recipients_are_masked_in_result_and_logs`, `test_smtp_failure_is_recorded_without_leaking_secrets`, `test_resend_http_error_is_recorded_without_body_or_key`, `test_live_send_with_incomplete_config_raises`, `test_secrets_are_redacted_in_settings_display`, `test_outgoing_email_rejects_bad_input`, `test_attachment_must_be_png_and_safe_filename`); `tests/unit/snapshot/test_validation_gate.py` (PII check). Residual: SPF, DKIM and DMARC on the sending domain are an operator task (T-02) |
| T-36 | TB9 | A web page in the user's browser calls the local UI (DNS rebinding, CSRF, cross-origin fetch) to read the profile or delete the CV, or posting or CV text causes XSS in the UI | Loopback bind only (non-loopback needs an explicit flag); Host header validation; CSRF tokens; restrictive CSP with no third-party assets; all job and CV text escaped; upload limits; no telemetry (SPEC-002 FR-31) | Done (tests/unit/ui/test_security_headers_host_csrf.py; tests/e2e/ui/test_ui_flow.py in headless Chromium; tests/unit/ui/test_cli_parity.py) |
| T-41 | TB5 | Automation submits an application: a bug, an injected instruction or a naive agent clicks Submit or presses Enter | Submit is not in the action space; `ActionGuard` denies submit-type clicks, Enter-submits and `requestSubmit()`; no ATS submit API is ever called; mock-ATS tests assert zero automated POSTs (SPEC-003 FR-4, FR-5). Extends T-27 Mitigations added: `ActionGuard` has no click, press, evaluate or submit verb at all (a custom widget is handled inside `select_option` and `check`); a read-only HTTP guard refuses any non-GET and any credential header for every host; a static test forbids attributes named `submit` or `requestSubmit` in the apply package. Residual: an element that the page wires to submit through JavaScript but that looks like a plain option or checkbox cannot be found statically; the user-only-submits design and the e2e never-submits test are the backstop | Done [A08, A09, A53, A60]: `tests/unit/apply/test_action_guard.py`, `tests/unit/apply/test_no_submit_api.py`, `tests/e2e/apply/test_never_submits.py::test_full_flow_zero_posts_before_harness_click`, bundled as the `apply-safety` CI gate (not yet run on GitHub; making it a required check is a maintainer action) |
| T-42 | TB5/A5 | A fabricated or unsupported answer is submitted in the user's name (invented years of experience, employers, metrics) | LLM only for unmapped or free-text fields, no tools; each answer cites profile spans; a verifier checks entities and numbers against the cited text; unsupported answers are never filled; user approves a review pack first (SPEC-003 FR-16, FR-17, FR-20) | Done [A46, A58, A59]: `tests/unit/apply/test_answer_verifier.py` (with hypothesis), `tests/eval/test_apply_answers_groundedness.py`, `tests/eval/test_redteam_apply.py`. Residual: the verifier is a conservative rule floor (numbers, dates, capitalised entities, skill labels) and cannot judge semantic claims such as "led the team"; the optional NLI layer (A48) is not built, and the silver-labelled answer set (A23) still needs a real labelling run |
| T-43 | TB5/A5 | A legally or personally sensitive answer is invented or inferred: right to work, sponsorship, clearance, criminal record, disability, demographics, salary, declarations | Fixed abstain categories: never LLM-answered or CV-inferred; filled only from user-entered `user_facts` after approval, else blank and flagged (SPEC-003 FR-18) Limits: matching is on English labels, so a mislabelled or non-English question falls through to the normal path, where the verifier and the user review still apply | Done [A32, A50]: `tests/unit/apply/test_abstain_categories.py`, `tests/eval/test_redteam_apply.py` |
| T-44 | TB5 | Navigation escapes the allowlist: lookalike hosts, redirects, iframes, popups or an embedded form on an employer page lead the browser to a phishing or off-policy site | Exact-host matching on every navigation, frame, popup and tab; off-list targets abort automation; LinkedIn and Indeed hard-blocked and not configurable; downloads denied (SPEC-003 FR-1, FR-9). Extends T-26 Mitigations added: the navigation guard is wired to Playwright and checks every navigation request, frame, popup and new tab; a violation is written to the audit log and ends the flow as `failed` (`left_allowlist`, exit code 3); URLs with userinfo, backslashes, non-ASCII or percent-encoded authorities are refused rather than normalised. Residual (A04 note): Playwright does not route the hops of a redirect chain, so a redirect to an off-list host is detected after the hop was issued, not prevented: the page is then sent to `about:blank` and automation ends, but the browser may already have made one request to that host. Preventing it would need `route.fetch(max_redirects=0)` for every navigation, which swaps Chromium's network stack for Playwright's (different TLS and header fingerprint) and was refused. The profile's popup block (A07) is a second layer | Done [A03, A04, A07]: `tests/unit/apply/test_allowlist.py`, `tests/e2e/apply/test_navigation_wiring.py` (redirect, iframe, popup), `tests/unit/apply/test_browser_profile_hygiene.py`. Headed permission-prompt behaviour is checked by hand only (headless Chromium denies prompts regardless) |
| T-45 | TB5 | A hostile form: honeypot fields, hidden inputs, labels carrying instructions, requests for passwords or card numbers | Hidden and honeypot fields are never touched; credential, payment and ID fields are refused; page text is data and cannot drive actions; red-team set with a zero-failure gate (SPEC-003 FR-15, FR-31, FR-33). Extends T-06 Mitigations added: the DOM snapshot is a fixed, reviewed read-only script whose output is size-capped (text 300 characters, 400 elements, 100 options); page text is data only; a bot wall stops all automation. Limits: label-based refusal matches English phrases and may refuse a long prose question that merely mentions "password" (accepted, safe direction) | Done [A21, A24, A28, A38, A59]: `tests/unit/apply/test_refused_and_honeypot_fields.py`, `tests/e2e/apply/test_fill_refuses_honeypots.py`, `tests/eval/test_redteam_apply.py` (28 gating runs, zero failures), `tests/eval/test_redteam_hostile_form_instructions.py` |
| T-46 | A12 | The audit log or application store is tampered with, or leaks answers and identity | Hash-chained append-only log with `audit verify`; owner-only permissions; values hashed by default; no values in structured logs; canary log-scan test (SPEC-003 FR-22). Extends T-11 Residual (A11 note): truncating the newest records leaves a valid chain, because the head hash is not anchored outside the store; on Windows `restrict_to_owner` is chmod 0600, which Windows honours only as the read-only bit, so owner-only protection relies on the user profile directory (a real ACL restriction is a follow-up). Audit data now lives in the owner-only CV store with its backup-before-migrate | Done [A10, A11, A12, A13]: `tests/unit/apply/test_audit_log_chain.py` (hash chain, tamper detection, canary log scan; the permission test is skipped on Windows) |
| T-47 | TB5/TB8 | A contribution or fork adds CAPTCHA solving, stealth plugins, fingerprint spoofing or proxy rotation, or the CAPTCHA stop is weakened | CI denylist on lockfile and source; the CAPTCHA stop is a gating red-team test; contributions adding circumvention are rejected by policy; stock pinned Playwright build only (SPEC-003 FR-6, FR-7). Residual risk: forks can remove controls (THREAT_MODEL 7.1) | Done [A05, A06, A67]: `scripts/check_no_stealth_denylist.py` (AST-based; also runs in CI), `tests/unit/test_no_stealth_denylist.py`, `tests/unit/apply/test_launch_args.py` (positive list of two launch arguments), `tests/eval/test_redteam_apply.py` (CAPTCHA stop). Residual unchanged: forks can remove controls |
| T-48 | TB5/A5 | A submission is recorded as successful when it was not (a click counted as success), or a user-attested record is passed off as confirmed | `confirmed` only with a confirmation-page rule match and stored evidence; `user_attested` is a distinct, user-command-only status; `submit_unconfirmed` otherwise (SPEC-003 FR-23). Extends T-11 Mitigations added: a confirmation rule needs both an ATS-specific path and a text marker, pages with validation-error wording never match, and the stored URL has no query or fragment; the page text itself is not stored, only its hash. Residual (A37-wiring note): the confirmation watcher sees the page only while the tool calls the browser API on its one-second tick, so a user who submits and closes the browser within about 1 s can leave the application at `filled_awaiting_user` with no evidence; the user then runs `apply mark-submitted` (recorded as `user_attested`, never `confirmed`). The path shapes and marker phrases of real confirmation pages are assumptions taken from the mock pack until the maintainer's real-site run (A66) | Done on mocks [A37, A54]: `tests/e2e/apply/test_confirmation_detection.py`, `tests/unit/apply/test_confirmation_rules.py`, `tests/unit/apply/test_confirmation_watcher.py`, `tests/unit/apply/test_tracking_funnel.py`; real-site confirmation pages not yet checked (A66 pending) |
| T-49 | A4 | Volume or repeat applications get the user flagged as a spam bot | One application in flight; daily cap and per-employer cooldown set in config only; duplicate guard; per-host pacing; cap changes logged (SPEC-003 FR-8, FR-21). Extends 7.1 Mitigation detail: the caps have no command-line override (an attempt is a usage error); the daily cap is a rolling 24 hours and "opened" means the application entered `opening`; the employer key is a normalised employer name until a real employer id exists | Done [A15, A49, A55]: `tests/unit/apply/test_caps_and_pacing.py`, `tests/unit/apply/test_preconditions_duplicate_guard.py` |
| T-50 | TB7/A13 | The pinned Playwright browser or an automated page exploits a browser vulnerability, or stale browser builds go unpatched | Stock pinned browser via the Playwright version with a documented update cadence; browser sandbox left on; no extensions; throwaway profile; allowlisted hosts only (SPEC-003 FR-3, FR-9, NFR-2) Mitigation added: `apply doctor` reports the installed Playwright version and the Chromium revision it pins and warns when the build is older than the 90-day cadence; it never installs or updates anything | Done [A06, A07, A65]: `tests/unit/apply/test_doctor.py`, `tests/unit/apply/test_launch_args.py`, `tests/unit/apply/test_browser_profile_hygiene.py` |
| T-51 | TB4 | Free-text answer drafting sends job text plus profile content to a cloud LLM outside the consent rules | Same `RedactionGate` and consent as SPEC-002; `AnswerContext` has no identity data or `user_facts`; identity values are typed locally and never sent; per-form call and token caps (SPEC-003 FR-16, FR-19). Extends T-14, T-21 | Done [A44, A45, A47]: `tests/unit/apply/test_answer_context.py`, `tests/unit/apply/test_llm_caps.py`, `tests/unit/apply/test_apply_service.py` (consent refusal exits 3) |

## 6. OWASP Top 10 for LLM Applications (2025) checklist

Tailored to Odyssean. "Where it applies" names the concrete stage.

| # | Risk | Where it applies in Odyssean | Controls | Status |
|---|---|---|---|---|
| LLM01 | Prompt injection | Job descriptions and company pages (indirect injection) enter enrichment, matching, explanation and form-answer prompts. CVs can also contain instructions | Treat all postings, pages and CVs as untrusted data; delimit and label untrusted blocks; instruction hierarchy in the system prompt; structured output only; no tools on enrichment and matching LLM calls; red-team set (section 8 of TEST_STRATEGY) gating merges; injection-marker detector that flags and drops suspicious postings from LLM stages | Planned [M3, M5] |
| LLM02 | Sensitive information disclosure | CV PII sent to providers; keys in prompts; the model repeating CV content in an explanation sent to a shared channel | Local-first CV processing; explicit opt-in before a CV reaches a hosted LLM; redaction before outbound calls; recall-weighted PII eval; log scrubbing; the snapshot never uses CV data | Planned [M5] |
| LLM03 | Supply chain | Python dependencies, model weights (bi-encoder, cross-encoder, GLiNER) downloaded from hubs, bundled ESCO and O*NET data, GitHub Actions, Docker base images | Lockfile with hashes, pip-audit, SHA-pinned actions, model revisions pinned by commit hash and checksum, safetensors only (no pickle) for downloaded weights, SBOM at release, licence gate | Planned [M0] |
| LLM04 | Data and model poisoning | Poisoned postings bias skills and salary enrichment and the weekly aggregates; poisoned vectors in the index; poisoned fixtures; user-supplied fine-tune data (none planned) | Source reputation weights; fixed-source-weight index and anomaly alerts on weekly stats; dedup and outlier filters on salary; golden sets frozen with hashes; no online learning from scraped text | Planned [M3, M4] |
| LLM05 | Improper output handling | LLM JSON feeding SQL, shell, HTML (email, charts), filenames or form fields | Pydantic validation of every LLM output; parameterised SQL only; HTML-escape in email templates; never `eval` or shell out with model text; field answers validated by type and length before pre-fill | Planned [M0] |
| LLM06 | Excessive agency | Browser agent for assisted apply; any future auto-actions | The agent can propose text and navigate only allowlisted hosts; no Submit tool; user clicks Submit; dry-run default; one application at a time; rate limits; kill switch; audit log | Done on mocks [M6 gate]: see T-41 to T-51; maintainer real-site run (A66) pending |
| LLM07 | System prompt leakage | Prompts live in an open-source repo, so prompts are public by design | Assume prompts are public: no secrets, keys or private logic in prompts; security never depends on prompt secrecy | Planned [M0] |
| LLM08 | Vector and embedding weaknesses | pgvector or local index of postings and CV chunks; embedding inversion of CV vectors; cross-user leakage (not applicable single-user); poisoned neighbours | CV embeddings stay local and are deleted with the profile; the index is per instance; ingest filters before embedding; the vector store is not exposed on a network port by default | Planned [M5] |
| LLM09 | Misinformation | Hallucinated skills or experience in explanations, gaps, CV tailoring and form answers; invented salary figures | Source-span verification for CV parse; every explanation and form answer must cite CV evidence; unsupported-claim rate as an eval metric; abstain when evidence is missing; `_validate_against_inventory` ported and extended to form answers (R-02 lesson 7) | Planned [M5, M6] |
| LLM10 | Unbounded consumption | Large postings, retries, agent loops (AIHawk hit step limits of 150), weekly run cost | Token and cost caps per run, per day and per stage; step limits on any agent loop; circuit breaker on repeated failures; cost report at the end of each run | Planned [M0] |

## 7. Responsible use and abuse

Odyssean is built to help one person find and apply to roles, and to publish aggregate statistics. It must be hard to turn into a spam cannon, a personal-data harvester or a discrimination engine. These are product risks, not only security risks, and they get explicit design controls.

### 7.1 Mass auto-apply misuse

- Risk: users or forks remove the human step, flood employers, and get banned or labelled as spam (R-02 lesson 6). Employers increasingly screen out automated applications.
- Controls:
  - The user clicks Submit. No Submit tool exists in the agent's action space.
  - Dry-run is the default. Real pre-fill requires an explicit flag.
  - Only one application in flight; configurable daily cap with a low default; per-employer cooldown.
  - Allowlisted ATS domains only; LinkedIn and Indeed hard-blocked from the apply flow.
  - Stop at CAPTCHAs and bot walls and hand control back to the human.
  - Every answer must cite CV evidence; "confirmed" status only after the confirmation page.
  - README and CLI state the stance: assisted, human-approved, low-volume.
- Residual risk: a fork can remove these controls. We cannot prevent that in an Apache-2.0 project; we keep the default distribution honest and do not ship circumvention features.
- Status: Done on the mock suite [M6]; the maintainer's real-site run (A66), the legal review (D5, before M7) and the `apply-safety` required check are pending.

### 7.2 Terms-of-service violations

- Risk: scraping or automating platforms whose terms forbid it (LinkedIn, Indeed). Enforcement history in R-03 5.1 shows commercial operators being sued; users who run a tool on their own account risk account bans.
- Controls:
  - Default-on connectors are limited to documented public endpoints and open data (R-03 tier A). Tier B connectors are opt-in with an acknowledgement. Tier C is not shipped (no direct LinkedIn/Indeed automation, no Jooble/Careerjet).
  - Per-connector metadata: tier, `tos_url`, `tos_reviewed_on`, rate limit, `publication` (`aggregate_ok` / `aggregate_noncommercial` / `never`), attribution text. CI fails when a review is overdue (quarterly).
  - robots.txt honoured for every non-API HTML fetch; identifying User-Agent; at most 1 request/s per host; stop on 401, 403, 429.
  - No proxy rotation, CAPTCHA solving, stealth plugins, anti-detect browsers or job-board credential storage anywhere in the codebase. PRs adding them are rejected.
  - DISCLAIMER in README and CLI `--help`.
- Status: Planned [M2].

### 7.3 Scraping personal data

- Risk: recruiter names, emails and phones in postings; HN handles; building profiles of individuals.
- Controls: strip contact data on ingest; no people-search connectors; retention TTL on raw descriptions; snapshot contains no personal data and suppresses cells with n<20; connectors that return profiles of individuals are rejected by contribution policy.
- Status: Planned [M2, M4].

### 7.4 Discriminatory matching

- Risk: a model may score candidates differently by name, gender, ethnicity, age or nationality signals; sponsorship filtering could be misused to exclude people; explanations could expose protected-characteristic inferences.
- Controls:
  - Name and contact redaction before any scoring step.
  - Name-swap (counterfactual) fairness probes: swap names across gender and ethnicity signals on identical CVs; the score delta must stay within a tolerance (provisional, see TEST_STRATEGY). Probes run in CI on the synthetic set and gate merges.
  - No protected-characteristic features; photo, age, date of birth and marital status are dropped at parse time.
  - Matching uses skills, experience and role evidence, with explanations that cite those.
  - Document limitations: this is a personal tool, not an employer screening tool; using Odyssean to screen candidates is out of scope and discouraged in the docs.
- Status: Planned [M5].

### 7.5 Maintainer-side abuse and brand risk

- The snapshot is non-commercial (decision D1: the maintainer's personal LinkedIn posts and email, no revenue). It uses all sources in aggregate only, with per-source attribution, never publishes row-level data, and refuses `never` sources. `aggregate_noncommercial` sources (Adzuna, Reed, DWP Work Hub, HN, search-proxy connectors) are included only when `snapshot.use = noncommercial`. Residual risk: no provider has confirmed this reading in writing, terms can change, and promotional value of the posts could be argued against it; mitigations are aggregates only, n<20 suppression, attribution, the quarterly review gate (T-32) and the one-line kill switch. See ADR-0002.
- Security contact and vulnerability disclosure policy: SECURITY.md with a private reporting channel (Planned [M0]).

## 8. Legal posture (not legal advice)

This section summarises engineering assumptions from docs/research/R-03 so contributors design consistently. It is not legal advice. A solicitor should review before the v1.0 launch, particularly the public snapshot and any commercial reuse. Items marked (inference) in R-03 are inferences, not settled law.

- **Contract (platform terms).** LinkedIn and Indeed forbid scraping and automation of their applications (R-03 5.1). Enforcement so far has targeted commercial operators (hiQ, Proxycurl, ProAPIs) rather than library authors, which is an observation and not a safe harbour (R-03 5.6). Posture: no LinkedIn/Indeed fetching or automation; link-out only through opt-in search-proxy connectors.
- **Computer Misuse Act 1990.** No UK court has ruled on scraping public pages; risk rises with login walls, ignored objections, bypassed bot defences or disruptive load (R-03 5.2). Posture: no credentialed scraping of third parties, no bypass, stop on blocks and on objection from a domain.
- **Database right and copyright.** A published dataset mirroring a large share of one board's listings is where database-right risk concentrates; descriptions are literary works (R-03 5.3). Posture: store descriptions locally only, link out, publish multi-source aggregates, never full descriptions. The s29A CDPA exception is for non-commercial research and is not relied on.
- **UK GDPR and DUAA 2025.** Postings contain third-party personal data; the ICO treats scraping as high-risk, invisible processing and expects necessity, minimisation and transparency (R-03 5.4). A user running the tool for their own job hunt may fall under the household exemption; a public snapshot does not, so it must contain no personal data. The maintainer, who distributes code but processes no user data, is unlikely to be a controller of user instances (inference). CVs stay local unless the user opts in to a hosted LLM; this keeps the user's own special-category data under their control.
- **Source-specific terms.** Adzuna and DWP terms are personal-use or non-commercial and require attribution. Decision D1 treats the snapshot as non-commercial and uses these sources in aggregate with attribution, gated by `snapshot.use`. This is a risk acceptance, not a provider-confirmed permission; it ends the day the snapshot earns revenue.
- **Licences.** No AGPL/GPL dependencies and no CC BY-NC data in the distribution; attribution for ESCO and O*NET.
- **Disclaimer.** README and CLI show: no affiliation with any source; users are responsible for complying with each source's terms and local law; no warranty.

## 9. Security work items and review cadence

| Item | Milestone | Owner |
|---|---|---|
| CI security gates: pip-audit, gitleaks, licence check, SHA-pinned actions, Dependabot | M0 | Maintainer |
| SECURITY.md, `.env.example`, SecretStr config, log redaction filter | M0 | Maintainer |
| Connector contract: declared hosts, constrained HTTP client, metadata CI check | M2 | Maintainer |
| Snapshot hardening: DMARC, PII scan on rendered email, anomaly alert, Railway token scoping | M4 | Maintainer |
| Prompt-injection and PII-leak red-team sets running in CI (gating subset runs; the LLM stages run against an obedient stub) | M5 | Maintainer |
| Assisted-apply threat review (re-run this document) | before M6 release | Maintainer: documented at the A68 docs gate (T-41 to T-51 merged into section 5.6); sign-off pending |
| Full threat-model review and external eyes (solicitor for section 8, a peer for sections 5 to 7) | M7 | Maintainer |
| Quarterly source ToS re-review (enforced by the snapshot build gate, T-32) | quarterly | Maintainer |

Update triggers (CLAUDE.md): new trust boundary, new data store, new external integration, new agent tool, new default-on connector.

## 10. Open questions

1. LinkedIn publication of the snapshot versus Adzuna and DWP terms: resolved as a risk acceptance by D1 (non-commercial, aggregates only, attribution). Remaining: solicitor review before M7.
2. Whether to offer an optional encrypted-at-rest profile store for user CVs (affects T-14, T-20); currently relies on OS-level protection.
3. Whether a vulnerability-reporting bounty is in scope (currently no).
4. Whether the apply allowlist should be user-extensible, and if so what acknowledgement it needs. Outcome for M6 (SPEC-003 open question 4, PLAN-003 A68): no allowlist extension is offered or documented. The built-in floor is the Greenhouse, Lever and Ashby hosts, no command-line flag or environment variable changes it, and LinkedIn and Indeed are hard-blocked and refused at config load. The `[apply] allowlist` table in the config file still accepts extra hostnames, but no adapter, fixture or confirmation rule exists for them, so such hosts are unsupported; an acknowledgement for user extension is not designed. Revisit after the legal review.

### 10.1 SPEC-004 additions (storage and observability) (IDs T-53 to T-56 continue after the SPEC-002/003 threats)

- **T-53 Raw postings written while fetching.** PII is stripped in the sink before the first write, so the database never holds unstripped text even after a crash; the `pii_removed` provenance count is not kept for these rows. Mitigation: the existing `pii_stripped` CHECK.
- **T-54 Analytics store.** `job_skill`, `job_observation`, `snapshot_metric` and `company` hold derived, non-personal data. Suppressed snapshot cells store no value or count, so the store cannot be used to undo small-cell suppression.
- **T-55 Observability egress.** The healthcheck URL (a secret, never logged; failures log the error type only) and the optional OTLP endpoint are the only new outbound paths, both off by default. Spans, events and alerts carry ids, statuses, counts and error types, never posting text, URLs or error messages; messages pass the redactor.
- **T-56 Forced unlock.** `runs unlock --force` can release a live run's lock; the holder's next heartbeat raises `RunLockLostError`, so it stops rather than races. It is a local, operator-only command.

## 11. Merged additions (SPEC-002 and SPEC-003)

Status: both sets of additions are merged. SPEC-002 content (T-33 to T-40, A12, A13, TB9) is in sections 2 to 5 (11.1 below is a pointer); SPEC-003 content (T-41 to T-51) is in section 5.6 (11.2 below is a pointer). IDs continue from T-32; SPEC-004's storage and observability threats are T-53 to T-56 (section 10.1). Status values as in the header.

New trust boundary and stores: TB9, A12 and A13 are in sections 4 and 2; SPEC-003 adds the apply audit log and application records to A12 and the pinned Playwright build to A13.

### 11.1 SPEC-002 (CV and matching, M5)

Merged into sections 2, 4 and 5 (assets A12 and A13, boundary TB9, threats T-33 to T-40) by C87, with statuses tied to named tests. Remaining open items for the M5 gate are listed in [docs/M5_GATE.md](M5_GATE.md).

### 11.2 SPEC-003 (assisted apply, M6)

Merged at the M6 docs gate (PLAN-003 A68): T-41 to T-51 are rows of the section 5.6 table, with the mitigations and residual risks recorded while the controls were built. TB9, A12 and A13 above apply to assisted apply too (the apply tables live in the A12 store).
