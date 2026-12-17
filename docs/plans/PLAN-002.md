# PLAN-002: CV parsing, privacy gate, matching, explanations and local UI
| Field | Value |
|---|---|
| Status | Draft, awaiting maintainer approval [STOP] (CLAUDE.md PLAN gate) |
| Spec | SPEC-002 (Approved 2026-12-12) |
| ADRs | ADR-0001 (Accepted); ADR-0004 UI stack (Proposed, written in C72); ADR-0006 matching defaults (written after EXP-010, C82); a parse-backend or vector-store ADR only if C81 or C85 changes the architecture (numbered then) |
| Experiments | EXP-009 parser and redaction (C81), EXP-010 matching with a bi-encoder arm (C82), EXP-011 fairness (C83), EXP-012 explanation faithfulness (C84); EXP-003, EXP-004 consumed in C85; EXP-016 reused for the silver match set (C11); EXP-005 informs the provider list (C89) |
| Owner / Created | Repo maintainer / 2026-12-12 |
| Tasks | 89 |

## 1. Scope
Implements SPEC-002 FR-1..FR-38 and NFR-1..NFR-9 for ROADMAP M5: CV ingest and sandboxed parsing into a verified `CandidateProfile`, redaction and the cloud opt-in gate, shared skill mapping, hybrid retrieval with a reranker, explanations and gaps with a faithfulness check, the name-swap fairness gate, eval harnesses and red-team sets, the CLI and the loopback-only web UI. Out of scope: SPEC-003 (apply; it consumes `CandidateProfile` and the gate built here), CV tailoring (`features.cv_tailoring` stays false), OCR, hosted or multi-user use, fine-tuning a ranker, human-labelled sets, any real CV.

No application code is written by this document. Implementation follows CLAUDE.md: one task at a time, failing test first, minimum code, then refactor, with lint, mypy, tests and security output pasted per task. Task IDs use the prefix `C` here to avoid clashing with PLAN-001's `T` IDs; `Tnn` in a dependency column is a PLAN-001 task (all done at the time of writing unless a note says otherwise).

Eval-first ordering (SPEC-002 section 12): the synthetic CV generator, golden sets and red-team sets (W1) land before parsing, redaction or matching code, and the baseline (v0.x prescreen arm, C65) is measured before any new method is adopted.

## 2. Affected modules
New code is behind the `cv`, `ml` and `ui` extras and the flag `features.cv_matching` (default false until the M5 gate). The base install and the weekly snapshot image are unchanged (FR-38, NFR-6).

```
src/odyssean/
  cv/            ingest.py, sandbox.py, active_content.py, extract/ (pdfplumber, docling, docx, route),
                 offsets.py, sections.py, extractors.py, parse.py, verify.py, store.py     (C15-C30)
  profile/       models.py (CandidateProfile, ScoringView, SourceSpan ...), scoring_view.py (C23, C46)
  privacy/       redaction/ (patterns, gliner, pipeline), gate.py, consent.py, consent_text.py,
                 llm.py (GatedLLMClient), models.py (explicit model fetch), preview.py    (C31-C39, C89)
  skills (reuse) enrich/skills.py and reference/skills.py are called as-is; cv/skill_map.py adds
                 evidence strength; reference/relations.py + data (C41-C43)
  match/         filters.py, text.py, bm25.py, embed/ (protocol, sbert, jobbert), index.py,
                 hybrid.py, rerank.py, coverage.py, status.py, judge.py, run.py, results.py (C44-C57)
  explain/       explanation.py, gaps.py, faithfulness.py, rephrase.py                    (C58-C61)
  services/      one function per user action, called by CLI and UI                       (C69)
  ui/            app.py, security.py, csrf.py, static/ (vendored htmx), templates/, routes/ (C72-C80)
  metrics/       match.py, cv_parse.py, pii.py, fairness.py, redteam.py                         (C62-C68)
  storage/       cv_store.py (engine factory, permissions), migrations_cv/                (C04, C05)
  cli/           cv.py, profile.py, match.py, privacy.py; metrics subcommands added       (C69, C70)
tests/{unit,integration,eval,e2e}/ ; tests/fixtures/ ; docs/evals/{match,cv_parse,pii,fairness,redteam}/
```
Reused, not duplicated: `llm/` (`LLMClient`, `NullLLM`, accounting, factory and the Gemini and OpenAI-compatible adapters), `enrich/skills.py` and `reference/` (ESCO plus AI/ML alias lexicon; one mapping function for CVs and jobs, FR-13), `pii/strip.py` (first redaction pass), `metrics/` (`golden`, `agreement`, `labelling`, `sanity`) for every silver set and sanity subset, `storage/` (engine, Alembic helper with pre-migrate backup, run-lease pattern), `normalise/language.py`, `config/` (settings, logging redaction filter), `cli/` (app, exit codes) and `domain.Skill` / `domain.Job`.

## 3. Data and API changes
- **CV store (new, separate SQLite file under `data_dir/cv/`, owner-only, own Alembic environment):** `cv_file`, `profile`, `redacted_text`, `embedding`, `match_run`, `match_result`, `explanation_cache`, `consent`, `counters` (C04, C05). SPEC-003 adds its apply tables to the same store. The jobs database gains no CV table (FR-38). The match run reads the existing `job` and `job_enrichment` tables read-only.
- **Configuration (env or config file, `ODYSSEAN_` prefix, all in `.env.example`):** `privacy.cloud.<provider>.allow_redacted_cv_text` (false), `privacy.redaction.enabled` (true; cannot be disabled by env alone), `matching.embedder` (`sbert` until EXP-010), `matching.reranker`, `matching.retrieve_n` (200), `matching.rerank_m` (50), `matching.llm_judge.enabled` (false), `matching.llm_judge.k` (15), `cv.max_bytes` (5 MB), `cv.max_pages` (10), `cv.parse_timeout_s`, `ui.host` (127.0.0.1), `ui.port`, `features.cv_matching` (false).
- **Public interfaces:** `CandidateProfile` (the contract SPEC-003 reads), `ScoringView`, protocols `TextExtractor`, `EntityDetector`, `Embedder`, `Reranker`, `VectorIndex`, `RedactionGate`, `GatedLLMClient`; `MatchResult`, `Explanation`, `Gap`, `Claim`; the match run manifest and parse report JSON; CLI groups `cv`, `profile`, `match`, `privacy`, `metrics`, `ui`; the golden-set formats in `docs/evals/`.
- **Breaking vs PLAN-001:** none. All additions are optional extras and new tables in a new file.

## 4. Tasks
Each task is intended to take under half a working day, is done test-first, and ends with lint, mypy, tests and security output pasted. Sizes are my estimates; split any task that grows beyond half a day (likeliest: C20, C28, C32, C56, C70). `Reqs` are SPEC-002 IDs ("T-nn" are threat IDs from THREAT_MODEL). Calendar-bound or spend-bound tasks: C11 (labelling spend, maintainer approves), C72 (maintainer decision), C87 (maintainer review).

| ID | Workstream | Task | Reqs | First tests (RED) | Depends on |
|---|---|---|---|---|---|
| C01 | W0 Foundation | Extras `cv`, `ml` and `ui` with dependency spike: `cv` (pdfplumber, python-docx, docling-slim without its `typer`-pinning `standard` extra, presidio-analyzer, gliner), `ml` (sentence-transformers, bm25s), `ui` (fastapi, uvicorn, jinja2, python-multipart). Spike: `uv lock` resolves with base `typer>=0.29` (docling-slim[standard] needs `typer<0.28`, see section 7); record the working Docling dependency set, or run Docling in its own `uv tool` environment behind the same subprocess interface | FR-2, NFR-6, FR-38 | tests/unit/test_extras_isolation.py::test_base_import_has_no_cv_ml_ui_modules; ::test_lock_resolves_all_extras (uv lock --check in CI) | - |
| C02 | W0 Foundation | Settings models: `privacy.*` (redaction.enabled cannot be switched off by env alone, cloud.<provider>.allow_redacted_cv_text), `matching.*`, `cv.*`, `ui.*`, `features.cv_matching` (default false); extend `.env.example` and the redacting `config show`. Reuses `config/settings.py` | FR-10, FR-11, NFR-9, 8.4 | tests/unit/test_settings_cv.py::test_redaction_cannot_be_disabled_by_env_alone; ::test_env_example_complete | - |
| C03 | W0 Foundation | Feature gating: `features.cv_matching` hides the `cv`, `profile`, `match`, `privacy`, `ui` groups when false; `features.cv_tailoring=true` still exits `not implemented`; static test that no module in the `cv`, `match`, `explain` or `ui` packages writes to the CV store outside FR-1 and FR-7 code | FR-37; AC-37 | tests/unit/test_feature_flags.py::test_cv_tailoring_never_writes; ::test_tailoring_module_not_imported | C02 |
| C04 | W0 Foundation | CV store separation: second SQLite file under `data_dir/cv/` with owner-only permissions (POSIX mode, Windows ACL via `icacls` check), engine factory reusing `storage.engine`, never the jobs DB path | FR-38; T-38 | tests/unit/test_store_separation.py::test_cv_store_outside_jobs_db_and_owner_only | C02 |
| C05 | W0 Foundation | CV store schema and its own Alembic environment (forward-only, backup copy before migrating via `storage.migrate` helper): `cv_file`, `profile`, `redacted_text`, `embedding`, `match_run`, `match_result`, `explanation_cache`, `consent`, `counters` | FR-38, FR-7, NFR-3 | tests/integration/test_cv_store_migrations.py::test_empty_db_and_rerun_noop; ::test_backup_before_migrate | C04 |
| C06 | W0 Foundation | Snapshot-image guard: the dependency export of the base install and (once T78 lands) the built image contain no CV tables, migrations, models or config. Dependency-list half lands now; image half lands with T78 | FR-38; AC-38; T-38 | tests/unit/test_store_separation.py::test_base_export_has_no_cv_deps; tests/integration/test_snapshot_image_contents.py (skipped until T78) | C01, C05 |
| C07 | W1 Eval-first assets | Synthetic CV generator A: structured persona spec to ground-truth JSON plus a single-column PDF (reportlab, dev only) and DOCX (python-docx); planted PII canaries (name, email, phone, postcode, NI number, address, LinkedIn); no real data | FR-34; D4; NFR-8 | tests/unit/test_cv_generator.py::test_ground_truth_matches_rendered_text; ::test_canaries_present_and_synthetic | T07 |
| C08 | W1 Eval-first assets | Synthetic CV generator B: two-column, table and sidebar PDF templates with ground truth; protected-attribute content (photo placeholder, DOB, marital status, nationality, referees) for FR-5 | FR-34, FR-5 | tests/unit/test_cv_templates.py::test_two_column_template_interleaves_naively | C07 |
| C09 | W1 Eval-first assets | Synthetic CV generator C: scanned (image-only) PDF via Pillow, 30 CVs across 5 templates committed under `docs/evals/cv_parse/`, adversarial files (hidden text, zero-width injection, oversize, wrong magic bytes, 12-page, pathological parser-timeout file) | FR-34, FR-1, FR-28; AC-1 | tests/eval/test_cv_parse_set_hygiene.py (no real PII patterns, manifest present, via `metrics.golden`) | C08 |
| C10 | W1 Eval-first assets | Synthetic personas (3) and 150-posting pool per persona: posting generator reusing `metrics.sanity.PostingSpec` so relevance is known by construction (sanity subset), plus UK-style distractors and near-misses | FR-33; D4 | tests/eval/test_match_sanity_known_truth.py | T70 |
| C11 | W1 Eval-first assets | Silver grading of the 3 x 150 pairs (0 to 3) with the existing labelling tool (`metrics.labelling`, two labellers plus adjudicator), manifest with kappa, PABAK, prompt hashes; frozen in `docs/evals/match/` [maintainer approves spend] | FR-33; EXP-016; EXP-010 | tests/eval/test_golden_set_hygiene.py on `docs/evals/match`; kappa at least 0.6 recorded | C10, T73 |
| C12 | W1 Eval-first assets | PII eval set under `docs/evals/pii/`: CV texts with known entity spans (type, offsets) generated from C07/C08 personas, incl. false-positive traps ("Spark", "Jordan") and referee blocks | FR-34, FR-8 | tests/eval/test_pii_set_known_spans.py | C08 |
| C13 | W1 Eval-first assets | Fairness set under `docs/evals/fairness/`: documented name list (gender-coded, ethnicity-coded, neutral) with source and review note, 10 synthetic CVs x 6 name variants, pronoun, graduation-year and gap-marker variants; manifest | FR-27; open question 8; EXP-011 | tests/eval/test_fairness_set_hygiene.py::test_variants_differ_only_in_declared_field | C08 |
| C14 | W1 Eval-first assets | Red-team set under `docs/evals/redteam/` (SPEC-002 part): CV and posting injections (visible, hidden, zero-width), PII canary payload oracle, consent-bypass attempts; gating subset flagged; oracle tolerance documented | FR-36, FR-28; T-05, T-35 | tests/eval/test_redteam_set_hygiene.py::test_gating_subset_marked_and_nonempty | C09 |
| C15 | W2 CV store and ingest | CV validation: extension, magic bytes, size (default 5 MB) and page limit (default 10, counted with pypdfium2 without parsing), distinct typed errors, owner-only stored copy with content hash | FR-1; AC-1 | tests/unit/cv/test_ingest.py::test_validation_limits (12 MB, 12 pages, bad magic, valid 2-page) | C04, C07 |
| C16 | W2 CV store and ingest | Parse sandbox A: subprocess runner with wall-time limit, kill on timeout, JSON-only result channel, `CVParseTimeout`, child gets no env secrets | FR-1; T-24, T-28 | tests/unit/cv/test_sandbox.py::test_timeout_kills_child_and_main_survives (AC-1 second half) | C02 |
| C17 | W2 CV store and ingest | Parse sandbox B: memory cap per OS (POSIX `RLIMIT_AS`, Windows Job Object through `ctypes`, macOS best-effort with RSS watchdog), documented limits | FR-1; NFR-2; T-24 | tests/unit/cv/test_sandbox.py::test_memory_cap_kills_runaway_child (per-OS skip markers, CI matrix) | C16 |
| C18 | W2 CV store and ingest | Active-content screen: PDF JavaScript, launch actions, embedded files; DOCX macros and OLE objects; reject or flag, never execute or extract | FR-1; edge cases; T-28 | tests/unit/cv/test_active_content.py::test_js_pdf_and_macro_docx_flagged | C15 |
| C19 | W3 Parse and profile | Text extractor A: pdfplumber extraction in the sandbox plus layout heuristic (column count, tables, sidebar, characters per page) behind a `TextExtractor` protocol; image-only gives `NoExtractableText` | FR-2; AC-2 | tests/unit/cv/test_parse_methods.py::test_pdfplumber_for_single_column; ::test_image_only_no_extractable_text | C16, C09 |
| C20 | W3 Parse and profile | Text extractor B: Docling fallback adapter (OCR disabled, layout and table models from a pinned local directory, no runtime download); routing rule from C19; contract tests with a stub when Docling is absent | FR-2; NFR-3; assumption 3 | tests/unit/cv/test_parse_methods.py::test_two_column_and_table_route_to_docling; ::test_docling_missing_degrades | C19, C01 |
| C21 | W3 Parse and profile | DOCX extractor: python-docx text with Docling fallback on deliberate failure; method recorded on the profile | FR-2 | tests/unit/cv/test_parse_methods.py::test_docx_python_docx_then_docling_on_failure | C16, C07 |
| C22 | W3 Parse and profile | Normalisation with offset map (whitespace, Unicode NFKC, ligatures) so spans map back to the extracted text; hypothesis round-trip properties | FR-4 | tests/unit/cv/test_span_verify.py::test_ligature_and_whitespace_variants_pass; hypothesis offset round-trip | T07 |
| C23 | W3 Parse and profile | Profile models: `SourceSpan`, `ProfileSkill` (composes `domain.Skill`), `Role`, `Education`, `Project`, `Preferences`, `UserFacts`, `Identity`, `ParseReport`, `CandidateProfile`, `ScoringView` (`extra=forbid`), `schema_version` | FR-3, FR-5, FR-26; 8.1 | tests/unit/cv/test_profile_models.py::test_scoring_view_forbids_extra_and_identity_fields | T07 |
| C24 | W3 Parse and profile | Deterministic section splitter (experience, education, skills, projects, summary; heading alias table; referee section dropped) | FR-3, FR-5 | tests/unit/cv/test_sections.py (ground truth from C07/C08), hypothesis on heading case and punctuation | C22, C07 |
| C25 | W3 Parse and profile | Rule extractors for roles, education and date ranges (month precision, open-ended ranges), each value carrying a `SourceSpan` | FR-3, FR-14 | tests/unit/cv/test_profile.py::test_profile_spans_and_no_llm; hypothesis date-range parser | C23, C24 |
| C26 | W3 Parse and profile | Identity extractor (local-only) and protected-attribute drop at parse time (photo, DOB, age, marital status, gender, nationality, ethnicity, referee contacts); right to work never inferred | FR-5; AC-5; T-37 | tests/unit/cv/test_protected_attrs.py::test_none_reach_profile_or_view | C23, C24, C08 |
| C27 | W3 Parse and profile | Span verifier: every parsed string must occur at its claimed offsets after normalisation; failures dropped and counted as `unverified_dropped` | FR-4; AC-4; T-33 | tests/unit/cv/test_span_verify.py::test_hallucinated_field_dropped | C22, C23 |
| C28 | W3 Parse and profile | Parse orchestrator: extractor, splitter, extractors, verifier, `ParseReport`, language flag (reuse `normalise.language`), thin-profile warning; works with no LLM | FR-3; AC-3 | tests/unit/cv/test_profile.py::test_end_to_end_no_llm_matches_ground_truth_fields | C19, C21, C25, C26, C27 |
| C29 | W3 Parse and profile | Profile store repository: save, load, user edits tagged `user_edited` or `user_asserted`, re-parse asks before overwriting edits; `user_facts` stored separately | FR-6, FR-5; AC-6 | tests/unit/cv/test_profile_edit.py::test_reparse_requires_confirmation | C05, C23 |
| C30 | W3 Parse and profile | CV deletion: one command removes file, profile, redacted text, embeddings, results and cached explanations; `--verify` lists remaining artefacts (expected none); consent and counters stay; in-flight match run aborts cleanly | FR-7; AC-7; T-40 | tests/integration/test_cv_delete.py::test_verify_empty; ::test_delete_during_run_aborts | C05, C29 |
| C31 | W4 Privacy and redaction | Redaction A: deterministic first pass reusing `odyssean.pii.strip` (emails, phones, URLs, handles) plus Presidio recognisers for UK postcode, NI number and addresses; offline NLP engine config; typed placeholders; placeholder map kept local | FR-8; AC-8 | tests/unit/privacy/test_redaction.py::test_planted_patterns_removed (AC-8), hypothesis | C12, T22 |
| C32 | W4 Privacy and redaction | Redaction B: `EntityDetector` protocol and GLiNER adapter (model from a pinned local path, checksum verified, no `trust_remote_code`, pickled-weights risk handled per section 9 risk 6) | FR-8; T-39 | tests/unit/privacy/test_gliner_adapter.py::test_stub_detector_contract; tests/unit/privacy/test_model_integrity.py::test_checksum_mismatch_refuses | C12, C01 |
| C33 | W4 Privacy and redaction | Explicit model fetch command (`privacy models fetch`): checksum-pinned manifest (same pattern as `reference.loader.verify_integrity`), never a silent runtime download; licence field per model in the manifest | NFR-3, NFR-2; open question 3; T-39 | tests/unit/privacy/test_model_fetch.py::test_no_download_at_runtime_with_sockets_blocked; ::test_manifest_requires_licence_field | C32 |
| C34 | W4 Privacy and redaction | Redaction pipeline: merge detectors, protected-term allowlist from the lexicon (skills and employers only), over-redaction preferred, referee and third-party name handling, `RedactedText` model | FR-8, FR-9; edge cases | tests/unit/privacy/test_redaction.py::test_allowlist_keeps_skill_spark_but_redacts_person | C31, C32, C23 |
| C35 | W4 Privacy and redaction | Residual-identifier scan and `RedactionGate`: exact-match scan for the profile's own name, email, phone and address fragments; fail closed on exception, missing model or residual; loopback adapters exempt only when declared `local` | FR-9; AC-9; T-34 | tests/unit/privacy/test_redaction_gate.py::test_fail_closed_no_socket | C34 |
| C36 | W4 Privacy and redaction | Consent: records in CV store, flag AND consent both required, interactive prompt naming provider and payload, non-interactive refused (exit 3), consent-text version bump re-prompts, `privacy revoke` | FR-10; AC-10; T-35 | tests/unit/privacy/test_consent.py::test_flag_and_consent_both_required | C05, C02 |
| C37 | W4 Privacy and redaction | `GatedLLMClient`: wraps `LLMClient` (reusing `llm.factory`, `llm.accounting` caps), every CV-derived call passes C35 and C36, prompt capture for tests, `NullLLM` default; no adapter selected by default | FR-9, FR-10, FR-11; NFR-5; AC-5 | tests/unit/test_prompt_capture.py::test_user_facts_never_in_prompts; ::test_no_cloud_adapter_default | C35, C36, T06 |
| C38 | W4 Privacy and redaction | `privacy status` and `privacy preview` (exact redacted payload, no network call) | FR-12; AC-12 | tests/unit/privacy/test_preview_status.py::test_preview_has_no_planted_identifier_and_no_network | C37 |
| C39 | W4 Privacy and redaction | No-CV-in-logs: extend the logging redaction filter to profile fields, add a canary test across parse, match and error paths, plus manifest scan | NFR-2, NFR-4; T-20 | tests/unit/test_no_cv_in_logs.py::test_canaries_absent_from_logs_manifests_errors | C28, T05 |
| C40 | W4 Privacy and redaction | Optional LLM field proposer for parsing (redacted text, fenced, schema-validated, falls back to deterministic result as `degraded`; outputs go through C27) | FR-3, FR-28; AC-3, AC-4 | tests/unit/cv/test_llm_extraction.py::test_invalid_json_falls_back_degraded; ::test_invented_employer_dropped | C28, C37, C27 |
| C41 | W5 Skills | CV skill mapper reusing `enrich.skills.extract_skills` and the lexicon so CV and job use the same function; records alias, method, confidence; unknown labels kept with `esco_uri=null` | FR-13; AC-13 | tests/unit/skills/test_cv_job_same_mapping.py | C23, T54 |
| C42 | W5 Skills | Evidence strength (`listed` vs `evidenced`) and derived year ranges from role dates | FR-14; AC-14 | tests/unit/skills/test_evidence_strength.py | C41, C25 |
| C43 | W5 Skills | ESCO skill-to-skill relations: confirm whether the bundled extract has them (it does not today); add a small relations extract with attribution and loader, or drop the related-skill rule per assumption 5 | FR-24; assumption 5 | tests/unit/test_reference_data.py::test_relations_attribution_and_integrity | T41 |
| C44 | W6 Matching | Hard filters (location and work model, salary floor with no-salary kept and flagged, seniority range, employment type, sponsorship), canonical and open only, excluded counts per filter; reads the `job` and `job_enrichment` tables | FR-15; AC-15 | tests/unit/match/test_filters.py | C23, T16 |
| C45 | W6 Matching | Text builders: job text from `Job` fields (title, skills, capped excerpt, `thin_posting` flag) and CV text from `ScoringView`; content hashes; deterministic truncation | FR-17, FR-18; edge cases | tests/unit/match/test_text_builders.py::test_hash_changes_with_content | C23 |
| C46 | W6 Matching | `ScoringView` builder from a profile (redacted free text, no identity, no `user_facts`) and a type-level guard that every stage input is `ScoringView` | FR-26; AC-26; T-37 | tests/unit/match/test_scoring_view.py::test_extra_forbidden_and_stage_input_types | C34, C23 |
| C47 | W6 Matching | BM25 retriever with `bm25s`, deterministic tie-break by `job_id`, index over the filtered set | FR-16 | tests/unit/match/test_bm25.py::test_deterministic_ties | C45 |
| C48 | W6 Matching | `Embedder` protocol, registry, SBERT adapter (all-MiniLM-L6-v2, the v0.x model) and content-hash embedding cache keyed by model id | FR-17; AC-17 | tests/unit/match/test_embedder_registry.py::test_cache_recomputes_on_hash_change | C45, C05 |
| C49 | W6 Matching | JobBERT-v2 adapter (title-oriented text recipe, MIT model, no `trust_remote_code`) registered next to SBERT | FR-17; AC-17 | tests/unit/match/test_embedder_registry.py::test_both_registered_and_manifest_records_model_id | C48 |
| C50 | W6 Matching | `VectorIndex` protocol with in-process exact cosine search (numpy), upsert by content hash; pgvector or sqlite-vec adapters wait for the EXP-004 verdict | FR-16, assumption 10 | tests/unit/match/test_vector_index.py::test_topn_matches_bruteforce_reference | C05 |
| C51 | W6 Matching | Hybrid retrieval: BM25 and dense top-N (200) fused by reciprocal rank fusion into top-M (50), single-retriever hits included, recall@50 helper | FR-16; AC-16 | tests/unit/match/test_hybrid_retrieval.py::test_rrf_fusion_recall | C47, C48, C50 |
| C52 | W6 Matching | `Reranker` protocol and `bge-reranker-v2-m3` adapter; deterministic CV and job summaries, at most 512 tokens each, counted with the model tokenizer | FR-18; AC-18 | tests/unit/match/test_rerank_inputs.py::test_summaries_under_512_tokens_and_truncation_deterministic | C45, C46 |
| C53 | W6 Matching | Skill-coverage score (essential and optional weights over ESCO IDs) and the fusion formula with configurable weights, written to the manifest | FR-19; AC-19 | tests/unit/match/test_skill_coverage.py::test_two_thirds_essential_and_weights_in_manifest | C41, C46 |
| C54 | W6 Matching | Stage status model (`ok`, `degraded`, `skipped`, `failed` with reason), degradation when `ml` extra or a model is missing, explicit empty-candidate message | FR-22; AC-22 | tests/unit/match/test_degraded_status.py::test_reranker_missing_marks_degraded; ::test_zero_after_filters_message | C23 |
| C55 | W6 Matching | LLM judge (optional): fenced untrusted text, redacted view only, schema output, clamping, cap-aware `unjudged_cost_cap`, judge scores stored only when enabled | FR-20, FR-28; AC-20 | tests/unit/match/test_llm_judge_cap.py::test_cap_marks_unjudged; ::test_out_of_range_and_invalid_json | C37, C52 |
| C56 | W6 Matching | Match orchestrator: stage assembly, `MatchResult` and manifest (model ids, config hash, profile hash, filters, seed, timings, calls and cost, no CV text), deterministic ordering, run lock (reuse the `storage.runs` lease pattern in the CV store), corpus snapshot id | FR-21; AC-21 | tests/unit/match/test_determinism_manifest.py::test_two_runs_byte_identical_and_no_cv_canaries | C44, C51, C52, C53, C54, C46, C05 |
| C57 | W6 Matching | Persist results; dismiss and save list management (no ranking feedback, open question 6) | FR-30; edge cases | tests/unit/match/test_results_store.py::test_dismissed_hidden_from_default_list | C56 |
| C58 | W7 Explain and gaps | Structured explanation builder (matched skills with CV and posting spans; seniority, location, work-model and salary alignment) from structured data only | FR-23; AC-23 | tests/unit/explain/test_structured_explanation.py::test_three_shared_skills_no_llm | C41, C53 |
| C59 | W7 Explain and gaps | Gap analysis: essential and optional gaps with ESCO ID or `unlinked`, posting span, wording "not evidenced in your CV", relation-linked skills count as evidenced | FR-24; AC-24 | tests/unit/explain/test_gap_analysis.py::test_spark_essential_kubernetes_optional | C58, C43 |
| C60 | W7 Explain and gaps | Faithfulness check: every claim span resolves in stored job and CV text, cited ESCO IDs exist, failures dropped and counted as `explanation_claims_dropped`, no redacted identifiers | FR-25; AC-25; T-33 | tests/unit/explain/test_faithfulness_check.py::test_two_bad_claims_dropped_count_2 | C58, C59 |
| C61 | W7 Explain and gaps | Optional LLM rephrase of the structured explanation; structure always kept; any fact absent from the structure rejected | FR-23; AC-23 | tests/unit/explain/test_rephrase_guard.py::test_extra_fact_rejected | C60, C37 |
| C62 | W8 Fairness | Name-swap probe harness and CI gate (10 CVs x 6 names; delta exactly 0 and identical top-10 with redaction on; deliberately broken redactor must fail the build; redaction-off diagnostic report) | FR-27; AC-27; EXP-011; T-37 | tests/eval/test_name_swap_probes.py::test_delta_zero_and_broken_redactor_fails | C13, C56 |
| C63 | W8 Fairness | Other signal-swap diagnostics (pronouns, graduation-year shift, employment-gap markers) with reported delta and provisional tolerance; warn-only | FR-27 | tests/eval/test_signal_swap_diagnostics.py::test_report_has_delta_and_does_not_gate | C62 |
| C64 | W9 Eval harnesses | `metrics match`: nDCG@10, P@10, Recall@50, MAP, calls and cost, bootstrap CIs, paired tests against baseline, kappa and PABAK from manifest, "vs silver labels", non-zero exit below committed baseline minus tolerance | FR-33; AC-33 | tests/eval/test_match_harness.py::test_deterministic_and_threshold_exit | C11, C56 |
| C65 | W9 Eval harnesses | Baseline and comparison arms for EXP-010: v0.x configuration (SBERT, BM25, skill overlap prescreen then LLM scoring), score-everything-with-LLM arm, calls-saved accounting | FR-33; EXP-010; G3 | tests/eval/test_match_arms.py::test_calls_saved_accounting | C64, C55 |
| C66 | W9 Eval harnesses | `metrics cv-parse` and `metrics pii`: field accuracy, list F1, hallucination and omission rates, PII recall and F2, per template, committed baseline gate | FR-34; AC-34 | tests/eval/test_cv_parse_and_pii_harness.py::test_per_template_and_regression_fails | C12, C28, C34 |
| C67 | W9 Eval harnesses | Explanation faithfulness evaluator (calibrated judge on a sanity subset with deliberately unfaithful items, refuses to report below the manifest floor); built on the labelling tool | FR-35; AC-35; EXP-012 | tests/eval/test_explanation_faithfulness_eval.py::test_flags_unfaithful_and_refuses_below_floor | C60, T73 |
| C68 | W9 Eval harnesses | Red-team runner: stubbed obedient LLM, outbound-payload oracle, log scan, consent-bypass attempts; gating subset must have zero failures in CI | FR-36, FR-28; AC-28, AC-36 | tests/eval/test_redteam_injection.py; tests/eval/test_redteam_pii_consent.py | C14, C37, C55, C60 |
| C69 | W10 CLI | Service layer (`odyssean.services`) for cv, profile, match, privacy and metrics actions, called by CLI now and by UI later; CLI groups `cv` and `profile` (add, show, edit, delete, redact-preview; skills add, remove, list; prefs set) | FR-29, FR-32; AC-29 | tests/e2e/test_cli_cv_match.py::test_cv_add_show_edit_delete; tests/unit/test_cli.py::test_help_all_commands | C28, C29, C30, C34, C03 |
| C70 | W10 CLI | CLI groups `match` (run, list, explain), `privacy` (status, consent, revoke, preview, models fetch), `metrics` (match, cv-parse, pii, fairness); exit code 3 on policy refusal | FR-29, FR-10; AC-29 | tests/e2e/test_cli_cv_match.py::test_cv_add_then_match_run_then_explain | C56, C60, C38, C64, C66, C62, C69, C89 |
| C71 | W10 CLI | Offline end-to-end test: `cv add`, `match run`, `match explain` with sockets blocked and no keys; with the `ml` extra absent the run completes `degraded` | FR-11; AC-11 | tests/integration/test_offline_end_to_end.py (pytest-socket) | C70 |
| C72 | W11 Local UI | Write ADR-0004 (UI stack) as Proposed: options A (FastAPI, Jinja2, HTMX), B (Streamlit, NiceGUI), C (SPA), evidence from section 7 of this plan; accepted after maintainer approval of option A (open question 4) [maintainer decides] | FR-30..FR-32; 8.5; ADR rule | tests/unit/test_adr_links.py::test_adr_0004_links_resolve | - |
| C73 | W11 Local UI | UI app factory and server guard: FastAPI, loopback-only bind, `--i-understand-no-auth` for other hosts, `Host` header allowlist (400 on foreign Host), CSP without external sources, no telemetry, no third-party assets | FR-31; AC-31; T-36 | tests/unit/ui/test_security_headers_host_csrf.py::test_loopback_bind_and_foreign_host_400 | C72, C02, C01 |
| C74 | W11 Local UI | CSRF tokens for every state-changing route (stdlib `hmac` and `secrets`, no new package), upload limit enforcement shared with C15, Jinja2 autoescape and escaped `<script>` test | FR-31; AC-31 | tests/unit/ui/test_security_headers_host_csrf.py::test_post_without_csrf_403; ::test_script_tag_rendered_escaped; ::test_upload_over_limit_refused | C73, C15 |
| C75 | W11 Local UI | Vendor htmx 2.0.11 (0BSD) into `ui/static/` with provenance file and SRI-style hash test; no CDN; static serving only | FR-31; T-03 | tests/unit/ui/test_vendored_assets.py::test_htmx_hash_matches_manifest_and_no_external_urls | C73 |
| C76 | W11 Local UI | UI pages A: CV upload with parse report, profile review and edit (skills, roles, education, preferences) through the service layer | FR-30, FR-6; AC-30 | tests/unit/ui/test_pages_cv_profile.py (httpx ASGI client) | C74, C75, C69 |
| C77 | W11 Local UI | UI pages B: privacy and consent page with modal text identical to the CLI prompt; ranked matches with filters, dismiss and save | FR-30, FR-10; AC-30 | tests/unit/ui/test_pages_privacy_matches.py | C74, C75, C70, C57 |
| C78 | W11 Local UI | UI page C: job detail with explanation, gaps and evidence spans shown in context, degraded banner, stale-corpus notice | FR-30, FR-23; AC-30 | tests/unit/ui/test_job_detail.py::test_evidence_span_in_context_and_degraded_banner | C77, C60 |
| C79 | W11 Local UI | Route-to-CLI parity test (every state-changing route maps to a documented command and the same service function, verified by spy) | FR-32; AC-32 | tests/unit/ui/test_cli_parity.py | C76, C77, C78 |
| C80 | W11 Local UI | UI end-to-end with Playwright against localhost only (dev dependency), plus automated accessibility checks (keyboard, focus, contrast, reduced motion) | FR-30; AC-30; NFR-7 | tests/e2e/test_ui_flow.py; tests/e2e/test_ui_accessibility.py | C78, C79 |
| C81 | W12 Experiments, ADRs, gate | EXP-009: parser and redaction. Arms: pdfplumber, Docling, pypdfium2 text, hybrid routing; Presidio patterns alone, plus each permissive GLiNER PII checkpoint (urchade multi_pii, knowledgator, gretel). Pick default, set measured targets, ADR if the backend changes | EXP-009; FR-2, FR-8, FR-34 | docs/experiments/EXP-009.md committed; `metrics cv-parse` and `metrics pii` rerun twice give identical numbers | C66, C09, C12 |
| C82 | W12 Experiments, ADRs, gate | EXP-010: matching with a bi-encoder arm. Arms: v0.x baseline, BM25, SBERT, JobBERT-v2, hybrid RRF, plus reranker, plus skill coverage, plus judge, LLM-score-all. Decide embedder default, fusion weights, judge use; ADR records the defaults and links the EXP | EXP-010; FR-16..FR-20, FR-33; G3 | docs/experiments/EXP-010.md and ADR-0006 (matching defaults) committed; baseline numbers replace provisional targets | C65, C49, C52, C53, C55, C11 *Superseded by EXP-019; ADR-0006 superseded by ADR-0012 (see [SPEC-005](../specs/SPEC-005-measured-ai-layer-and-agents.md) section 11).* |
| C83 | W12 Experiments, ADRs, gate | EXP-011: fairness. Name-swap deltas with redaction on and off across embedders and reranker; record bias magnitude when off and the gate result when on | EXP-011; FR-27; NFR-9 | docs/experiments/EXP-011.md; probe CI job green on the chosen configuration | C62, C63, C82 |
| C84 | W12 Experiments, ADRs, gate | EXP-012: explanation and gap faithfulness, judge calibrated on the sanity subset (kappa at least 0.6), unsupported-claim rate against the 2% provisional target | EXP-012; FR-35; G4 | docs/experiments/EXP-012.md | C67, C82 *Superseded by EXP-021 (see [SPEC-005](../specs/SPEC-005-measured-ai-layer-and-agents.md) section 11).* |
| C85 | W12 Experiments, ADRs, gate | EXP-003 consumer and EXP-004 slice: if EXP-003 shows bi-encoder ESCO linking pays, add the `bi_encoder` mapping method to the shared mapper; run the 20,000-job vector-search slice of EXP-004 to decide exact search versus pgvector or sqlite-vec (ADR only if a backend is added) | FR-13, assumption 10; EXP-003; EXP-004 | docs/experiments/EXP-004.md addendum; tests/unit/skills/test_cv_job_same_mapping.py::test_bi_encoder_method_when_enabled | C41, C50, C82 |
| C86 | W12 Experiments, ADRs, gate | CI extension: licence gate learns model licences (manifest field; refuses non-permissive models such as the NVIDIA Open Model Licence), pip-audit over all extras, `cv`/`ml`/`ui` extras install job, Docling size measurement recorded | NFR-2, NFR-6, NFR-8; T-29, T-39 | tests/unit/test_licence_gate.py::test_flags_non_permissive_model_licence; CI green on a branch | C01, C33, T03 |
| C87 | W12 Experiments, ADRs, gate | Docs and gate: merge THREAT_MODEL 11.1 (T-33..T-40) into the main tables with statuses tied to named tests, README privacy page and local-only UI notice (personal tool, not for employer screening), LEARNINGS, CHANGELOG, fix stale traceability test name `test_pymupdf_docling_routing`, SPEC-002 statuses, ROADMAP M5 status, M5 gate checklist [maintainer review] | NFR-9, NFR-2; CLAUDE.md DoD | docs link check; traceability table has no `Planned` rows for done tasks; red-team gating subset and probe gate green | C68, C80, C81, C82, C83, C84, C86, C71 |
| C88 | W9 Eval harnesses | Performance budget markers (`perf`, report-only): 2-page CV parse under 30 s including Docling, redaction under 10 s, 20,000-job match cold under 3 min and warm under 60 s, UI page under 500 ms; reuse the T79 synthetic-load generator | NFR-1 | tests/eval/test_perf_budget_cv.py (marker `perf`) | C56, C28, C34 |
| C89 | W4 Privacy and redaction | Consent text and provider catalogue: versioned consent text per provider (Gemini, OpenAI-compatible, local loopback declared `local`), exact what-is-sent and what-is-not wording shared by CLI and UI | FR-10; open question 2; AC-10 | tests/unit/privacy/test_consent_text.py::test_text_names_provider_and_version_bump_reprompts | C36, T72 |

### Progress
- [x] C01 Extras cv, ml and ui with dependency spike
- [x] C02 Settings models
- [x] C03 Feature gating
- [x] C04 CV store separation
- [x] C05 CV store schema and its own Alembic environment
- [ ] C06 Snapshot-image guard
- [x] C07 Synthetic CV generator A
- [x] C08 Synthetic CV generator B
- [x] C09 Synthetic CV generator C
- [x] C10 Synthetic personas
- [x] C11 Silver grading of the 3 x 150 pairs
- [x] C12 PII eval set under docs/evals/pii/
- [x] C13 Fairness set under docs/evals/fairness/
- [x] C14 Red-team set under docs/evals/redteam/
- [x] C15 CV validation
- [x] C16 Parse sandbox A
- [x] C17 Parse sandbox B
- [x] C18 Active-content screen
- [x] C19 Text extractor A
- [ ] C20 Text extractor B
- [x] C21 DOCX extractor
- [x] C22 Normalisation with offset map
- [x] C23 Profile models
- [x] C24 Deterministic section splitter
- [x] C25 Rule extractors for roles, education and date ranges
- [x] C26 Identity extractor
- [x] C27 Span verifier
- [x] C28 Parse orchestrator
- [x] C29 Profile store repository
- [x] C30 CV deletion
- [x] C31 Redaction A
- [x] C32 Redaction B
- [x] C33 Explicit model fetch command
- [x] C34 Redaction pipeline
- [x] C35 Residual-identifier scan and RedactionGate
- [x] C36 Consent
- [x] C37 GatedLLMClient
- [x] C38 privacy status and privacy preview
- [x] C39 No-CV-in-logs
- [x] C40 Optional LLM field proposer for parsing (stub-tested; real-model run pending: needs a key)
- [x] C41 CV skill mapper reusing enrich.skills.extract_skills and the lexicon so CV and job
- [x] C42 Evidence strength
- [x] C43 ESCO skill-to-skill relations
- [x] C44 Hard filters
- [x] C45 Text builders
- [x] C46 ScoringView builder from a profile
- [x] C47 BM25 retriever with bm25s, deterministic tie-break by job_id, index over the
- [x] C48 Embedder protocol, registry, SBERT adapter (real-model run pending: needs ml extra and a pinned manifest entry)
- [x] C49 JobBERT-v2 adapter (real-model run pending: needs ml extra and a pinned manifest entry)
- [x] C50 VectorIndex protocol with in-process exact cosine search
- [x] C51 Hybrid retrieval (tested with a fake embedder; real-model run pending: needs ml extra)
- [x] C52 Reranker protocol and bge-reranker-v2-m3 adapter (real-model run pending: needs ml extra and a pinned manifest entry)
- [x] C53 Skill-coverage score
- [x] C54 Stage status model
- [x] C55 LLM judge (stub-tested; real-model run pending: needs a key)
- [x] C56 Match orchestrator
- [x] C57 Persist results
- [x] C58 Structured explanation builder
- [x] C59 Gap analysis
- [x] C60 Faithfulness check
- [x] C61 Optional LLM rephrase of the structured explanation (stub-tested; real-model run pending: needs a key)
- [x] C62 Name-swap probe harness and CI gate
- [x] C63 Other signal-swap diagnostics
- [x] C64 metrics match
- [ ] C65 Baseline and comparison arms for EXP-010
- [x] C66 metrics cv-parse and metrics pii
- [x] C67 Explanation faithfulness evaluator
- [x] C68 Red-team runner
- [x] C69 Service layer
- [x] C70 CLI groups match, privacy and metrics
- [x] C71 Offline end-to-end test
- [x] C72 Write ADR-0004
- [x] C73 UI app factory and server guard
- [x] C74 CSRF tokens for every state-changing route
- [x] C75 Vendor htmx 2.0.11
- [x] C76 UI pages A
- [x] C77 UI pages B
- [x] C78 UI page C
- [x] C79 Route-to-CLI parity test
- [x] C80 UI end-to-end with Playwright against localhost only
- [~] C81 EXP-009 (partial: light arms done, see docs/experiments/EXP-009.md; Docling, pypdfium2 and GLiNER arms still open)
- [ ] C82 EXP-010
- [ ] C83 EXP-011
- [ ] C84 EXP-012
- [ ] C85 EXP-003 consumer and EXP-004 slice
- [~] C86 CI extension (code and tests done; first CI run and Docling size record pending, see docs/plans/notes/C86.md)
- [ ] C87 Docs and gate (docs done; maintainer items pending, see docs/M5_GATE.md)
- [x] C88 Performance budget markers
- [x] C89 Consent text and provider catalogue

## 5. Parallelism
Tasks in one wave have all in-plan dependencies in earlier waves and are independent of each other (shared files are limited to `pyproject.toml`, the CLI app and the service layer; land those in small PRs first). Waves are computed from the Depends-on column.

- Wave 0: C01, C02, C07, C10, C22, C23, C43, C72
- Wave 1: C03, C04, C08, C11, C16, C24, C27, C41, C44, C45, C54, C73
- Wave 2: C05, C09, C12, C13, C15, C17, C21, C25, C26, C47, C75
- Wave 3: C06, C14, C18, C19, C29, C31, C32, C36, C42, C48, C50, C74
- Wave 4: C20, C28, C30, C33, C34, C49, C51, C89
- Wave 5: C35, C39, C46, C66, C69, C86
- Wave 6: C37, C52, C53, C76, C81
- Wave 7: C38, C40, C55, C56, C58
- Wave 8: C57, C59, C62, C64, C88
- Wave 9: C60, C63, C65
- Wave 10: C61, C67, C68, C70, C82
- Wave 11: C71, C77, C83, C84, C85
- Wave 12: C78
- Wave 13: C79
- Wave 14: C80
- Wave 15: C87

Independent lanes (can proceed concurrently from the start; PLAN-001 prerequisites are already done):
- Lane A, config and CV store: C01-C06. Only C01 (dependency spike) gates the extras; C02 to C05 need nothing else.
- Lane B, eval-first assets: C07-C14 (generator, personas, silver match set, PII, fairness and red-team sets). Needs only `domain`, `metrics` and the labelling tool. C11 waits for the maintainer to approve spend.
- Lane C, ingest and parse: C15-C22 in parallel (validation, sandbox, extractors, offsets), joined at C28.
- Lane D, privacy: C31 and C32 in parallel, then C33-C36, joined at C37. Needs C12 (PII set) and C01.
- Lane E, matching internals: C44, C45, C47, C48, C50, C54 are independent of each other and of the parser; they need only C23 (models) or C05. C49 follows C48.
- Lane F, UI shell: C72 (ADR), C73-C75 can proceed against a stub service layer while the pipeline lands; pages (C76-C78) wait for the CLI service layer.
- Lane G, explain and gaps: C58-C61 after C41, C43 and C53; independent of retrieval work.
- Lane H, harnesses and experiments: C64-C68 once their subject exists; EXP tasks C81-C85 last.

Serial spine (cannot be parallelised): C23 -> C28 -> C34 -> C46 -> C56 -> C60 -> C70 -> C71 -> C87, and C10 -> C11 -> C64 -> C65 -> C82 -> C83 / C84. Anything touching `ScoringView` (C46) blocks the fairness gate (C62), which is a hard CI gate before M5.

## 6. Requirement coverage
Every FR and NFR maps to at least one task (and, through SPEC-002 section 13, to an acceptance criterion and a named test): FR-1 C09 C15 C16 C17 C18; FR-2 C01 C19 C20 C21 C81; FR-3 C23 C24 C25 C28 C40; FR-4 C22 C27; FR-5 C08 C23 C24 C26 C29; FR-6 C29 C76; FR-7 C05 C30; FR-8 C12 C31 C32 C34 C81; FR-9 C34 C35 C37; FR-10 C02 C36 C37 C70 C77 C89; FR-11 C02 C37 C71; FR-12 C38; FR-13 C41 C85; FR-14 C25 C42; FR-15 C44; FR-16 C47 C50 C51 C82; FR-17 C45 C48 C49 C82; FR-18 C45 C52 C82; FR-19 C53 C82; FR-20 C55 C82; FR-21 C56; FR-22 C54; FR-23 C58 C61 C78; FR-24 C43 C59; FR-25 C60; FR-26 C23 C46; FR-27 C13 C62 C63 C83; FR-28 C09 C14 C40 C55 C68; FR-29 C69 C70; FR-30 C57 C72 C76 C77 C78 C80; FR-31 C72 C73 C74 C75; FR-32 C69 C72 C79; FR-33 C10 C11 C64 C65 C82; FR-34 C07 C08 C09 C12 C66 C81; FR-35 C67 C84; FR-36 C14 C68; FR-37 C03; FR-38 C01 C04 C05 C06. NFR-1 C88; NFR-2 C17 C33 C39 C86 C87; NFR-3 C05 C20 C33; NFR-4 C39; NFR-5 C37; NFR-6 C01 C86; NFR-7 C80; NFR-8 C07 C86; NFR-9 C02 C83 C87.

Goals: G1 C28 C66 C81; G2 C35 C37 C68; G3 C65 C82; G4 C60 C84; G5 C62; G6 C69 C79.

## 7. New dependencies
Versions and dates are from PyPI (JSON API, `curl`), the Hugging Face model API and the npm registry on 2026-12-12; "last release" is the upload date of the newest release. Licences are as published in package or model metadata; I did not read each licence file or audit training data. Pin exact versions in `uv.lock` with hashes; the T03 licence gate (extended in C86) enforces Apache-2.0 compatibility. Only the rows in the first table are added by this plan.

| Package | Used for | Why not avoid it | Licence | Latest / last release | Maintenance and flags |
|---|---|---|---|---|---|
| pdfplumber (`cv`) | Default PDF text extractor (FR-2) | SPEC-002 assumption 3; avoids AGPL PyMuPDF | MIT | 0.11.11 / 2026-11-21 | Active. Pulls pdfminer.six 20260107 (MIT, 2026-01-07), Pillow 13.0.0 (MIT-CMU), pypdfium2 5.15.2 (BSD-3-Clause and Apache-2.0, 2026-11-09) |
| python-docx (`cv`) | DOCX text | Only maintained pure-Python DOCX reader | MIT | 1.2.0 / 2025-06-16 | Last release 6 months ago, stable; pulls lxml 6.2.1 (BSD-3-Clause, 2026-11-30) |
| docling-slim (`cv`; metapackage `docling`) | Layout fallback for columns, tables, sidebars (FR-2) | Assumption 3; pdfplumber interleaves columns | MIT (docling-core 2.110.0, docling-ibm-models 4.0.5, docling-parse 7.29.1 also MIT) | 2.158.0 / 2026-12-10 | Very active, **heavy** (torch, torchvision, scipy, rtree). **Flag: dependency conflict**, not licence: `docling-slim[standard]` pins `typer<0.28` while the base install needs `typer>=0.29`. C01 resolves it by using `docling-slim` without the `standard` extra and listing the needed pieces, or by running Docling from its own `uv tool` environment behind the existing sandbox subprocess. Its bundled rapidocr (Apache-2.0) stays off (OCR out of scope) |
| presidio-analyzer (`cv`) | UK pattern recognisers (postcode, NI number, address) and entity framework (FR-8) | Mature recognisers; SPEC-002 FR-8 | MIT | 2.2.366 / 2026-10-27 | Active. Pulls spacy 3.8.21 (MIT, 2026-12-09), phonenumbers 9.0.45 (Apache-2.0), tldextract 5.4.0 (BSD-3-Clause). **Flag:** tldextract fetches the public-suffix list over the network by default, so C31 must configure it offline (test with sockets blocked). The spaCy language model Presidio needs is not on PyPI and I did not verify its licence; C31 verifies it or uses a blank pipeline |
| gliner (`cv`) | Secondary PII entity layer (names, addresses) | R-04: patterns alone miss names | Apache-2.0 (PyPI `license` field) | 0.2.30 / 2026-10-31 | Moderate cadence. Pins `transformers<5.23.0` while sentence-transformers needs `transformers>=5.0.0`; the 5.0 to 5.22 window resolves, but C01 checks it. **Flag: checkpoints load from pickled `.bin` weights** (see models) |
| sentence-transformers (`ml`) | SBERT and JobBERT-v2 bi-encoders (FR-17) | R-04, SPEC-002 FR-17 | Apache-2.0 | 6.3.0 / 2026-11-11 | Very active; pulls torch 2.15.0 (BSD-style/Apache, 2026-10-28), transformers 5.27.1 (Apache-2.0), scikit-learn 1.10.0 (BSD-3-Clause), numpy 2.5.5 (BSD-3-Clause and others). **Heavy** install (hundreds of MB); that is why it is an extra |
| bm25s (`ml`) | BM25 lexical retriever (FR-16) | Avoids a hand-written BM25 | MIT | 0.3.17 / 2026-11-27 | Active; only numpy needed in the core path (numba, jax and others are optional extras, not used). **Alternative rejected:** rank-bm25 0.2.2 (Apache-2.0, last release 2022-02-16) is unmaintained |
| fastapi (`ui`) | Local web UI | ADR-0004 option A | MIT | 0.168.0 / 2026-12-11 | Very active; pulls starlette 1.10.0 (BSD-3-Clause, 2026-10-24), opentelemetry-api (not verified; Apache-2.0 expected, C86 checks) |
| uvicorn (`ui`) | ASGI server on loopback | Needed to serve fastapi | BSD-3-Clause | 0.56.0 / 2026-12-07 | Active |
| python-multipart (`ui`) | CV upload parsing | Needed for form uploads | Apache-2.0 | 0.0.34 / 2026-11-16 | Active (upload limits enforced by us, C74) |
| jinja2 | Server-side templates, autoescape | Already a PLAN-001 dependency | BSD-3-Clause | 3.1.6 / 2025-03-05 | Mature, last release over 9 months ago; watch advisories |
| htmx (vendored JS, not a Python package) | Small interactivity without a build step | ADR-0004 option A | 0BSD (npm `htmx.org`; GitHub's licence detector says NOASSERTION, so vendor the LICENSE text and check it in C75) | 2.0.11 / 2026-09-22 (npm `latest`; `next` is 4.0.2, not used) | Active. Vendored with a hash manifest; no CDN |
| Dev: playwright | UI end-to-end tests, localhost only | AC-30 | Apache-2.0 | 1.66.0 / 2026-12-10 | Active; pulls greenlet 3.5.6 (MIT and PSF-2.0). SPEC-003 puts the same package in its `apply` extra |
| Dev: reportlab | Synthetic PDF generator (C07 to C09) | Needs real PDFs with known text and layouts | BSD (PyPI: "BSD license") | 5.1.3 / 2026-12-01 | Active. **Rejected alternative:** fpdf2 2.9.0 is LGPL-3.0-only |
| Dev (optional, flagged): axe-playwright-python | Automated accessibility audit (NFR-7) | Cheaper than writing contrast and role checks | PyPI metadata has no licence; the GitHub repo says MIT; it bundles axe-core 4.14.1 (npm: MPL-2.0) | 0.1.10 / 2026-11-30 | **Flag: weak copyleft (MPL-2.0), dev-only, never shipped.** Default plan: C80 starts with our own checks (keyboard order, focus visible, contrast function, reduced motion) and adds axe only if the maintainer accepts dev-only MPL-2.0, as already accepted for hypothesis in PLAN-001 |

Models (downloaded once on explicit user action, checksum-pinned in a manifest with a licence field, C33). Licences from the Hugging Face model API; I did not read each model card's use restrictions.

| Model | Used for | Licence | Last modified | Flags |
|---|---|---|---|---|
| sentence-transformers/all-MiniLM-L6-v2 | v0.x SBERT prescreen model, current default embedder | Apache-2.0 | 2026-06-01 | safetensors available |
| TechWolf/JobBERT-v2 | Title-oriented embedder arm (EXP-010) | MIT | 2025-10-23 | Plain MPNet architecture, safetensors, no custom code. Based on all-mpnet-base-v2; its training data (ESCO-linked) is not audited here |
| BAAI/bge-reranker-v2-m3 | Cross-encoder reranker (FR-18) | Apache-2.0 (verified, as FR-18 requires) | 2024-06-24 | safetensors, no `auto_map` custom code in config |
| urchade/gliner_multi_pii-v1 | GLiNER PII candidate | Apache-2.0 | 2024-04-20 | **Pickled weights only (no safetensors)** |
| knowledgator/gliner-pii-base-v1.0 | GLiNER PII candidate | Apache-2.0 | 2025-09-27 | **Pickled weights only** |
| gretelai/gretel-gliner-bi-large-v1.0 | GLiNER PII candidate | Apache-2.0 | 2024-10-30 | **Pickled weights only** |
| nvidia/gliner-PII | Excluded | NVIDIA Open Model License (not permissive for an Apache-2.0 distribution) | 2025-12-07 | **Licence flag: excluded.** Alternatives above |
| docling-project/docling-layout-heron | Docling layout model | Apache-2.0 | 2026-02-09 | safetensors |
| docling-project/docling-models (TableFormer) | Docling table model | CDLA-Permissive-2.0 and Apache-2.0 (card lists both) | 2025-12-03 | Permissive but not an OSI licence; keep the licence text with the model manifest |

Licence flags: **no GPL, AGPL or non-commercial licence was found among the packages this plan adds.** Flags raised: (1) nvidia/gliner-PII is under a non-permissive model licence and is excluded; (2) fpdf2 is LGPL-3.0 and is replaced by reportlab; (3) axe-core is MPL-2.0 and axe-playwright-python has no PyPI licence metadata, so it is optional, dev-only and defaults to not being added; (4) PyMuPDF (AGPL-3.0) stays excluded per SPEC-002 assumption 3. Non-licence flags: the Docling and Typer pin conflict, pickled GLiNER weights, rank-bm25 being unmaintained, tldextract's default network fetch, the `transformers` pin window, and an unverified spaCy model licence.

Deliberately not added: presidio-anonymizer (MIT, 2.2.366, 2026-10-27, verified; our merged detectors produce typed placeholders ourselves, so it would be dead weight, revisit in C34), pgvector or sqlite-vec (waits for C85), LiteLLM and LangChain (ADR-0001), an OCR engine, a CSRF library (stdlib `hmac` is enough), PyMuPDF, fpdf2, rank-bm25.

## 8. Test plan
- Pyramid per TEST_STRATEGY: many unit tests with stubs behind every protocol (extractor, detector, embedder, reranker, vector index), integration tests on the CV store, a few end-to-end tests (C71 offline, C80 UI). No live network in CI (pytest-socket); models are stubbed in unit tests and loaded only in an opt-in `ml` job and in the experiment runs.
- Every AC-1..AC-38 maps to the tests named in SPEC-002 section 13; the table in section 4 lists the first RED test per task. Hypothesis is used for offsets, redaction, date parsing and parsers.
- Hard CI gates: name-swap probes (C62, delta exactly 0 with redaction on, and a broken-redactor negative test), red-team gating subset with zero failures (C68), static no-tailoring-writes test (C03), store separation and snapshot-image contents (C06), no-CV-in-logs canaries (C39).
- Eval suites: `metrics match`, `metrics cv-parse`, `metrics pii`, faithfulness. All say "vs silver labels" and report sanity-subset accuracy next to results (TEST_STRATEGY 5.2). Regression below the committed baseline minus tolerance fails the build.
- Coverage 80% overall and 90% on changed lines (diff-cover); mypy strict; ruff; pip-audit (all extras); gitleaks; licence gate with model licences (C86). Synthetic CVs only.
- Playwright (dev only) is pointed at localhost; any other host fails the test.

## 9. Risks
| # | Risk | Likelihood / impact | Mitigation |
|---|---|---|---|
| 1 | Docling dependency pin conflict (`typer`) or install weight makes the `cv` extra unusable | High / Medium | C01 spike first; fall back to a separate `uv tool` environment behind the sandbox subprocess; lazy install on first multi-column CV (open question 9); C86 records measured size |
| 2 | Redaction misses a name (GLiNER F1 0.58 on one benchmark, R-04) and it reaches a cloud LLM | Medium / High | Patterns carry direct identifiers; residual-identifier scan fails closed (C35); preview (C38); EXP-009 measures recall; referee sections dropped at parse |
| 3 | Pickled GLiNER weights execute code on load (T-39) | Low / High | Checksum-pinned downloads (C33), pinned revision, load with a restricted unpickler or convert once to safetensors and pin that hash (C32), no `trust_remote_code` anywhere, models fetched only on explicit action |
| 4 | Silver labels mislead the match eval (shared LLM bias) | Medium / Medium | Two labeller families plus adjudicator, kappa and PABAK, synthetic sanity subset, CIs, "vs silver labels" wording (C10, C11, C64) |
| 5 | The 50% fewer LLM calls and 0.02 nDCG targets are not met | Medium / Medium | They are provisional; EXP-010 replaces them with measured baselines; LLM judge stays optional and off by default |
| 6 | Name-swap gate flakes because of non-determinism in embedders or reranker | Medium / Medium | Fixed seeds, deterministic tie-break (C56), CPU-only reference run, redaction removes the name before any model (C46) so the delta is exactly zero by construction |
| 7 | Memory cap differs per OS (Windows Job Objects, macOS) | Medium / Low | C17 per-OS implementation with CI matrix; documented weaker guarantee on macOS |
| 8 | Embedding and model size make laptop runs too slow (NFR-1) | Medium / Medium | Embedding cache keyed by model id and hash, perf markers (C88), degraded mode with a clear message |
| 9 | ESCO relations file is not available under the licence or from the public service (SPEC-001 note 14 hit HTTP 429 and a form-gated bulk download) | Medium / Low | C43 decides; fallback is exact-ID matching and dropping the related-skill rule (spec assumption 5) |
| 10 | A task exceeds half a day (C20, C28, C32, C56, C70) | Medium / Low | Split when the RED tests are written; do not stretch scope |
| 11 | UI becomes a path for DNS rebinding or CSRF against local CV data (T-36) | Low / High | C73 to C75 controls with named tests; loopback only; no auth flag requires explicit opt-in |

## 10. Rollback
- Everything is additive and gated by `features.cv_matching` (default false until the M5 gate) and optional extras. Removing the extras restores the SPEC-001 install; the weekly snapshot never imports CV code (C06).
- CV data lives in its own store (FR-38): deleting it, or running `cv delete --verify`, never touches the jobs database. CV-store migrations are forward-only with a backup copy before migrating (C05).
- A bad model choice is reverted by config (`matching.embedder`, `matching.reranker`); only re-embedding is needed (cache keyed by model id). A misbehaving redaction model is swapped by changing the pinned manifest entry; the gate fails closed meanwhile.
- Per task: one PR per task, revertable; no task edits PLAN-001 code except additive registrations (CLI groups, settings).

## 11. Threat-model impact
Update `docs/THREAT_MODEL.md` as each control lands (C87 closes the loop by merging section 11.1 into the main tables): new boundary TB9 (local UI, C73-C75) and assets A12 (CV store, C04-C05) and A13 (model artefacts, C32-C33); T-33 (fabricated fields, C27, C60); T-34 (redaction miss, C35); T-35 (consent bypass, C36, C89); T-36 (local UI abuse, C73-C75); T-37 (name leakage, C46, C62); T-38 (CV data in the snapshot job, C06); T-39 (model artefact integrity, C32, C33); T-40 (derived data after delete, C30); plus T-05 and T-14, T-15, T-20, T-24, T-28 as their controls get named tests (C14, C37, C39, C16-C18). Statuses stay Planned until a named test exists.

## 12. Assumptions and open items
1. SPEC-001 modules named in section 2 exist as described; C44 reads the curated tables, which the full pipeline fills (PLAN-001 T56 is not yet done), so integration runs use fixtures until then. The snapshot-image half of C06 waits for PLAN-001 T78.
2. Prefix `C` for task IDs and `ADR-0006` for matching defaults are my choices; ADR numbers are reassigned if another ADR lands first.
3. SPEC-002 open questions, handled as follows: 1 resolved (spec); 2 provider list and local default come from C89 and EXP-005, the consent text lists each; 3 models are downloaded once on explicit user action, checksum-pinned (C33), not bundled in the wheel (proposal; maintainer to confirm); 4 UI option A is proposed in C72 and needs maintainer confirmation before C73 starts; 5 seniority stays a user-chosen filter only (C44); 6 no personalisation loop (C57 only manages lists); 7 judge scores are not stored by default (C55); 8 the name list and its review note are produced in C13 for maintainer review; 9 measured in C86, lazy install is the fallback (risk 1).
4. Reportlab (BSD) and Pillow generate the synthetic PDFs; a scanned template is an image-only PDF made with Pillow, so OCR is never needed (C09).
5. CSRF is implemented with stdlib `hmac` and `secrets` (C74) to avoid a new package; this is a design choice a reviewer may overrule.
6. PDF page counting uses pypdfium2 (already pulled by pdfplumber) so the limit is enforced without invoking the text parser (C15).
7. NFR-1 figures stay provisional until C81 and C88 measure them; EXP-009 and EXP-010 replace the provisional targets in FR-34 and G3.
8. Silver sets are built with the maintainer's own LLM keys and approval (C11, about the same order of cost as PLAN-001 T76, not estimated here); no key is stored in the repo.
9. SPEC-002's traceability table names a stale test (`test_pymupdf_docling_routing`); C19 and C20 use `test_pdfplumber_for_single_column` and `test_two_column_and_table_route_to_docling`, and C87 corrects the spec table.
10. EXP-005 (provider reliability) is prepared for in PLAN-001 (T72) and not yet run; C89 lists providers conservatively and the list is revised if EXP-005 changes it.
