# PLAN-005: A measured AI layer and two bounded agents
| Field | Value |
|---|---|
| Status | Approved (maintainer, 2026-12-14, blanket approval of the plan) |
| Spec | SPEC-005 (Approved 2026-12-14) |
| ADRs | ADR-0002, ADR-0004, ADR-0005, ADR-0011 (consumed). New, numbered at the next free IDs: ADR-0012 AI defaults and gate tolerances (L43); ADR-0013 trace backend and GenAI convention version (L54); ADR-0014 agent framework (L64). ADR-0006 stays reserved by PLAN-002 for matching defaults; see assumption 3; ADR-0012 supersedes it (Decision 10) |
| Experiments | EXP-019 retrieval (L26, L40), EXP-020 enrichment (L30, L41), EXP-021 judge calibration (L35, L42), EXP-022 agent framework (L55, L64), EXP-023 agents against deterministic baselines (L83). Numbered after EXP-018; EXP-019 and EXP-021 supersede EXP-010 and EXP-012; EXP-011 stays reserved (assumption 3) |
| Owner / Created | Repo maintainer / 2026-12-14 |
| Tasks | 97 (27 need the maintainer: 22 marked `[maintainer]`, 5 `[maintainer review]`) |

## 1. Scope
Implements SPEC-005 FR-1..FR-60 and NFR-1..NFR-13 in six phases, each ending in a maintainer [STOP] gate. Phase 0 (SPEC-004 merged into main) is done. The ingestion pipeline is not touched and stays the baseline every AI component must beat.

No application code is written by this document. Implementation follows CLAUDE.md: one task at a time, failing test first, minimum code, then refactor, with lint, mypy, tests and security output pasted per task. Task IDs use the prefix `L` (AI layer) to avoid the `T`, `C` and `A` prefixes of PLAN-001 to PLAN-003 and the `M` of milestones. `[maintainer]` marks a task that needs the maintainer's own action: labelling, a key, spend approval, model checksums, a decision or a gate review. Tasks that only need review are marked `[maintainer review]`.

Order is fixed by dependence: labels and the harness (Phase 1) before any experiment (Phase 2); prompts as files and spans (Phase 3) before the agents that emit them (Phase 4); dashboards and the CI gate (Phase 5) after there is something stable to gate; packaging (Phase 6) last. No real LLM spend happens before Phase 2, and none without an estimate and approval (section 10).

## 2. Affected modules
New code sits behind new extras and flags. The base install and the weekly snapshot image are unchanged (FR-51, NFR-6).
```
src/odyssean/
  evals/        sample.py, pairs.py, cache.py, labels.py (models, hashing, manifest), freeze.py, verify.py,
                run.py (experiment runner), gate.py, report.py                                  (L04-L13, L24-L25, L87-L94)
  llm/          check.py (key check), recording.py (record/replay), live_guard.py, call_log.py   (L02, L20, L21, L47)
  prompts/      *.v<N>.md plus loader.py (text and SHA-256)                                      (L31, L45, L46)
  observability/ genai.py (attribute names, chat span), tool_spans.py, content.py                (L48-L51); existing tracing.py reused
  enrich/       llm_enrich.py (schema-validated LLM classifier), hybrid.py (router)             (L32, L33)
  match/        reuse arena, ranking, judge; judge cache gains a prompt hash                     (L27, L45)
  agents/       runtime.py (protocol, outcomes), loop.py, tools.py (registry, executor), proposals.py,
                transcript.py, scenarios.py, scoring.py
                discovery/ (tools, acceptance, baseline), analyst/ (tools, checker, draft, baseline) (L17-L19, L56-L79)
  mcp/          server.py, tools.py, guards.py                                                   (L80-L82)
  cli/          llm.py, eval.py, agent.py, mcp.py                                                (L02, L10, L60, L80, L87)
  ui/routes/    label.py (+ templates)                                                           (L11)
  storage/      eval_store.py, migrations_eval/                                                  (L24, L47, L60)
docs/evals/{human,agents}/ ; docs/evals/gates.toml ; deploy/grafana/ ; docs/AI_LAYER_GATE.md
tests/{unit,integration,eval,e2e}/{evals,agents,mcp,observability,deploy}/
```
Reused, not duplicated: `metrics/match_arena.py`, `metrics/ranking.py` (nDCG, bootstrap), `metrics/agreement.py` (kappa, PABAK), `metrics/golden.py` (hygiene, extended), the `LabelCache` idea in `metrics/labelling.py` (response cache keyed by model and prompt), `llm/accounting.py` (`BudgetedLLM`), `llm/structured.py`, `privacy/fence.py` and `privacy/llm.py` (fence, gate, consent), `privacy/injection.py`, `observability/tracing.py` (no-op tracer, OTLP), `cli/sources.py` (`checkable_sources`, `_sample`, `fetch_source`), `snapshot/store.py` (`snapshot_metric`), `storage/employers.py` (import format), the local UI stack (ADR-0004), `storage/migrate.py` (backup, Alembic helper) and `pii/strip.py`.

## 3. Data and schema changes
- **Label files (new, committed):** `docs/evals/human/{postings,pairs,relevance}/labels.v1.jsonl` and `manifest.json` (ids, `description_hash`, labels, hashes; no posting text). Local text cache `data_dir/eval/<set>/postings.jsonl` is git-ignored (L08).
- **Eval store (new, separate, own Alembic environment, forward-only with backup like the CV store):** one SQLite file under `data_dir/eval/` or PostgreSQL through `ODYSSEAN_EVAL_DATABASE_URL`. Revisions: `0001` `eval_run`, `eval_result` (L24); `0002` `llm_call` (L47); `0003` `agent_run`, `proposal` (L60). It is never in the snapshot image. This avoids touching the jobs database, whose migrations ship to production with the weekly image (NFR-2).
- **CV-store migration (one):** the judge cache gains a `prompt_hash` column (L45). It chains after the current CV-store head (expected `0003_judge_cache`; confirm with `alembic heads` before writing; LEARNINGS 2026-12-13 explains the chain), with a distinctive revision id and the schema-drift test.
- **Jobs database:** no migration in this plan. If EXP-020 adopts the hybrid, `method` and `llm_prompt_hash` columns on `job_enrichment` (jobs chain, after 0006) belong in a spec revision, not here.
- **Configuration (all in `.env.example`):** see SPEC-005 8.3. New extras: `mcp`, `agents-pydanticai` (experiment arm only), none for statistics.
- **Public interfaces:** `Tool`, `AgentSpec`, `AgentRuntime`, `AgentResult`, `Scenario`, `Transcript`, `RecordingClient`, `LabelItem`; CLI groups `llm`, `eval`, `agent`, `mcp`.
- **Breaking vs PLAN-001 to PLAN-004:** none. Everything is additive and flag-gated.

## 4. New dependencies
Per CLAUDE.md, each is justified, pinned and licence-checked. **Nothing below has been verified by me**: the licence and maintenance fields say what task L52 or the task that adds the package must confirm from the licence file and the registry. The licence gate (T-29) extends to every row.

| Package or service | Used for | Why not avoid it | Licence | Maintenance | Added by |
|---|---|---|---|---|---|
| `mcp` (official MCP Python SDK; extra `mcp`) | MCP server protocol (FR-47) | Hand-rolling JSON-RPC over stdio invites protocol drift | To verify (I expect a permissive licence) | To verify: release cadence, spec version supported | L80 |
| `pydantic-ai-slim` (extra `agents-pydanticai`) | The second arm of EXP-022 only | The experiment needs the real library; removed if not chosen | To verify | To verify; transitive packages measured in EXP-022 | L63 |
| `opentelemetry-semantic-conventions` | Not added. Attribute names live in `observability/genai.py` so one module absorbs convention changes. Check what the existing `otel` extra already pulls | Avoids a second moving pin | Apache-2.0 expected, to verify | n/a | L48 |
| Arize Phoenix, Langfuse, Grafana Tempo (services, not Python dependencies) | Candidate trace backends (FR-30) | Compared on evidence before any is adopted | To verify from each licence file. Flags to check, not conclusions: whether any is source-available rather than OSI-approved; whether Tempo and Grafana are AGPL (the licence gate denies AGPL as a dependency; a separate process in a compose example is not a dependency, but the maintainer decides) | To verify | L52 |
| Grafana and PostgreSQL container images (compose example only) | Phase 5 dashboards (FR-52) | The deliverable is a dashboard pack | Same check as above | Pin by digest | L85 |
| Existing, reused: `google-genai`, `hypothesis`, `pytest-socket`, `respx` or the current HTTP stub, `fastapi` stack | Key check, properties, offline tests, labelling page | Already approved | See PLAN-002 section 4 | n/a | n/a |
| Not added | LangGraph (only if EXP-022 finds real branching; ADR-0005), LangChain, LiteLLM, scipy (kappa and bootstrap exist in `metrics/`) | Weight and surface, ADR-0001 | n/a | n/a | n/a |
| To survey, not adopt (research step, L17 note) | inspect-ai, promptfoo, DeepEval as eval harness references | Own harness is small and needs pass^k, replay and our oracles; licence and fit unverified | To verify | To verify | L17 |

## 5. Tasks
Each task is intended to take under half a working day, is done test-first, and ends with lint, mypy, tests and security output pasted. Split any that grow (likeliest: L10, L27, L58, L73, L87). Labelling tasks are calendar-bound: do them in sessions of at most 50 items. `Reqs` are SPEC-005 IDs; "T-nn" are the threat IDs of SPEC-005 section 16.

| ID | Workstream | Task | Reqs and threats | First test (RED) | Depends on |
|---|---|---|---|---|---|
| **Phase 1: make evaluation possible** | | | | | |
| L01 | W1 Docs | After the SPEC gate: amend `docs/evals/README.md`, TEST_STRATEGY 5.1 and 5.2 and the ROADMAP (D4 note; new milestone M8 "Evaluated AI layer"); add `LabelQuality.HUMAN`; hygiene accepts human items only under `docs/evals/human/` and without `source_url` there | FR-6; D1; T-58 | tests/eval/test_human_set_hygiene.py::test_human_only_under_human_dir | SPEC-005 approved |
| L02 | W1 Key | `odyssean llm check`: provider model listing with a timeout, configured model must be listed, typed reasons, key never printed (Gemini via the existing SDK; OpenAI-compatible via its list endpoint) | FR-9; NFR-3 | tests/unit/llm/test_key_check.py::test_typed_reasons_timeout_no_key_in_output | - |
| L03 | W2 Labelling | Draft `docs/evals/human/rubric.md`: role-family and seniority definitions with worked examples, duplicate definition, relevance grades 0 to 3 (reuse the grade meanings in `docs/evals/match/README.md`); version string `rubric-v1` [maintainer review] | FR-8 | tests/unit/evals/test_rubric_gate.py::test_save_refused_without_rubric | L01 |
| L04 | W2 Labelling | Sampler core: pure seeded stratified selection (source, then role family and seniority with a floor of 10 per non-empty stratum), corpus id from sorted job ids | FR-1 | tests/unit/evals/test_sampler.py::test_seeded_stratified_floor_and_corpus_id | - |
| L05 | W2 Labelling | Sampler database reader: read-only SQLite opened inside `data_dir`, Postgres and foreign paths refused with exit 3, `aggregate_ok` sources only (ADR-0002) | FR-1; NFR-2; T-57 | tests/unit/evals/test_sampler.py::test_readonly_local_only_and_policy_filter | L04 |
| L06 | W2 Labelling | Duplicate-pair candidates: half from one dedup cluster, half near-miss from different clusters; cluster ids and similarity not carried into the output | FR-1 | tests/unit/evals/test_pair_sampler.py::test_halves_and_no_system_values_in_output | L05 |
| L07 | W2 Labelling | CV-job pairs: three synthetic personas, depth-pool top 10 of each retrieval arm plus a uniform draw from filtered open jobs, shuffled, arm identity dropped | FR-2 | tests/unit/evals/test_pair_sampler.py::test_pooled_and_uniform_halves_blind | L05 |
| L08 | W2 Labelling | Local text cache: stripped text copied at sampling time, `description_hash` check, `.gitignore` entry, PII strip again at display | FR-3; T-57 | tests/unit/evals/test_text_cache.py::test_stripped_hash_checked_and_ignored | L05 |
| L09 | W2 Labelling | Label item models, JSONL writer, SHA-256 hashing, manifest writer with `label_quality: human` and rubric version; no posting text allowed in a label file | FR-6; T-57 | tests/eval/test_human_set_hygiene.py::test_hash_no_text_human_only_here | L01 |
| L10 | W2 Labelling | Labelling service layer and CLI `eval label show|set|status`: no default, explicit `unsure` and `skip`, refuses save without choice or without an approved rubric | FR-4, FR-5, FR-8; T-58 | tests/unit/evals/test_no_generated_labels.py::test_no_default_save_without_choice_422 | L03, L08, L09 |
| L11 | W2 Labelling | Labelling page on the local UI (`features.labelling`, CSRF, loopback, keyboard operable) showing only stripped text; same service functions as L10 | FR-4; NFR-12; T-58 | tests/unit/ui/test_label_page.py::test_blind_csrf_flag_and_cli_parity | L10 |
| L12 | W2 Labelling | Static guards: labelling package imports no `odyssean.llm`, `enrich` or `match`; templates have no `checked` or `selected`; page shows no system value | FR-5; T-58 | tests/unit/evals/test_no_generated_labels.py::test_no_llm_import_no_preselect | L10, L11 |
| L13 | W2 Labelling | `eval freeze` (stratified dev and held-out split, repeat items, intra-rater kappa and PABAK, refuse unlabelled) and `eval verify` (hashes, `unavailable` for drifted text) | FR-7 | tests/unit/evals/test_freeze.py::test_split_repeats_kappa_and_unavailable | L09, L10 |
| L14 | W2 Labelling | [maintainer] Label about 200 postings (role family, seniority) and about 100 duplicate pairs, in sessions of at most 50; rubric version recorded | FR-4..FR-8 | manifest counts check in `eval verify` | L06, L11, L12, L13 |
| L15 | W2 Labelling | [maintainer] Label about 150 CV-job pairs (grades 0 to 3) | FR-2, FR-4 | manifest counts check in `eval verify` | L07, L11, L12, L13 |
| L16 | W2 Labelling | [maintainer] Freeze the three sets, read the manifests (intra-rater kappa, counts, seed), commit | FR-6, FR-7 | tests/eval/test_human_set_hygiene.py on the real sets | L14, L15 |
| L17 | W3 Harness | Scenario schema and loader (id, tags, inputs, stubbed tools, deterministic oracles); survey note on inspect-ai, promptfoo, DeepEval | FR-10 | tests/unit/agents/test_scenarios.py::test_oracles_deterministic_only | - |
| L18 | W3 Harness | Transcript model and writer: one record per step, hashes, redacted arguments, no secrets | FR-11; NFR-3; T-59 | tests/unit/agents/test_transcript.py::test_one_record_per_step_no_canary | L17 |
| L19 | W3 Harness | pass@k and pass^k with the unbiased estimators; edge cases | FR-12 | tests/unit/agents/test_scoring.py::test_pass_at_k_pass_pow_k_known_values | - |
| L20 | W3 Harness | Record and replay `LLMClient` wrapper keyed by provider, model, prompt hash, sampling and input hash; `RecordingMissError`; replay is the default in tests | FR-13; NFR-9; T-66 | tests/unit/llm/test_recording.py::test_replay_offline_and_miss_raises | - |
| L21 | W3 Harness | Live-run guard: `--live`, printed estimate, approval amount, refuses unset price, `BudgetedLLM` caps, marker `live` excluded by default | FR-14; NFR-1; T-65 | tests/unit/llm/test_live_guard.py::test_estimate_approval_price_and_cap | L20 |
| L22 | W3 Harness | [maintainer] Run `odyssean llm check` against the Gemini key (M5 gate B2) and write the approval convention you will use for spend | FR-9, FR-14 | live `llm check` exit 0 (not a CI test) | L02 |
| L23 | W3 Gate | [maintainer] Phase 1 gate: tick `docs/AI_LAYER_GATE.md` section 1, review label manifests, merge T-57 and T-58 rows and A14 into THREAT_MODEL, CHANGELOG | G1 | docs link check; no `Planned` row for finished tasks | L16, L18, L19, L20, L21, L22 |
| **Phase 2: three pre-registered experiments** | | | | | |
| L24 | W4 Experiments | Eval store: engine factory, owner-only file, own Alembic environment, migration `0001` (`eval_run`, `eval_result`), backup before migrate, drift test | FR-15 | tests/integration/test_eval_store_migrations.py::test_empty_db_rerun_noop_and_drift | - |
| L25 | W4 Experiments | `eval run` runner and manifest (commit, dirty flag, lock hash, hardware class, seeds, data hashes, models, prompt hashes, command, EXP blob hash) | FR-15, FR-20; NFR-8 | tests/unit/evals/test_run_manifest.py::test_manifest_fields_and_rerun_identical | L24 |
| L26 | W4 Experiments | [maintainer review] Write EXP-019 (retrieval) from the template before any run: hypothesis, six arms, nDCG@10, latency, cost, decision rule, no absolute target; decision rule: beat BM25 with the paired 95% bootstrap interval excluding zero, and state the minimum detectable difference (SPEC-005 Decisions 3 and 6) | FR-16, FR-20 | tests/eval/test_preregistration.py::test_exp019_sections_nonempty | L16, L25 |
| L27 | W4 Experiments | Retrieval arm runner on the human pairs (adapt the match arena): BM25, SBERT, JobBERT-v2, hybrid RRF, plus reranker, plus judge; bootstrap intervals; paired differences to the best deterministic arm | FR-16 | tests/eval/test_exp019_harness.py::test_six_arms_intervals_paired | L25 |
| L28 | W4 Experiments | Per-arm latency (p50, p95) and cost per 1,000 queries capture, with hardware class | FR-16; NFR-8 | tests/eval/test_exp019_harness.py::test_latency_and_cost_fields | L27 |
| L29 | W4 Experiments | [maintainer] Pin model checksums for SBERT, JobBERT-v2 and the reranker in `models_manifest.json` (M5 gate B1) | FR-16; T-39 | tests/unit/privacy/test_model_integrity.py (existing) green with real entries | - |
| L30 | W4 Experiments | [maintainer review] Write EXP-020 (enrichment): arms, routing rule, metrics, decision rule | FR-17, FR-20 | tests/eval/test_preregistration.py::test_exp020_sections_nonempty | L16, L25 |
| L31 | W4 Experiments | Prompt registry: `prompts/<name>.v<N>.md`, loader returning text and SHA-256, unknown name refused | FR-28 | tests/unit/test_prompt_registry.py::test_hash_stable_unknown_refused | - |
| L32 | W4 Experiments | LLM enrichment classifier: prompt file, Pydantic output with closed enums, fenced stripped text, fallback to the rule value, fallback counter | FR-18; NFR-5; T-60 | tests/unit/enrich/test_llm_enrich_schema.py::test_invalid_falls_back_and_counted | L31, L20 |
| L33 | W4 Experiments | Hybrid router: route only role family `other`, seniority `unknown`, or an unparsed currency amount | FR-17 | tests/unit/enrich/test_hybrid_router.py::test_routes_only_uncertain_cases | L32 |
| L34 | W4 Experiments | Enrichment arm runner: rules, llm, hybrid; accuracy and macro-F1 per field (routed and unrouted), routed share, cost per 1,000 postings | FR-17 | tests/eval/test_exp020_harness.py::test_arms_metrics_and_cost | L25, L33 |
| L35 | W4 Experiments | [maintainer review] Write EXP-021 (judge calibration): grade collapse for kappa, weighted kappa, decision rule (kappa at least 0.6, TEST_STRATEGY row 13) | FR-19, FR-20 | tests/eval/test_preregistration.py::test_exp021_sections_nonempty | L16, L25 |
| L36 | W4 Experiments | Judge calibration metrics: kappa, PABAK, weighted kappa, confusion matrix, bias, intervals, intra-rater ceiling | FR-19 | tests/eval/test_judge_calibration.py::test_kappa_pabak_weighted_bias_known_values | L25 |
| L37 | W4 Experiments | Pre-registration check: results carry the EXP blob hash; test fails if the decision-rule section changed after results exist | FR-20 | tests/eval/test_preregistration.py::test_rule_hash_unchanged_after_results | L25 |
| L38 | W4 Experiments | Decision-rule evaluator and negative-result rendering: every arm in the table, default unchanged when the rule is not met | FR-21 | tests/eval/test_negative_results.py::test_losing_arm_reported_default_unchanged | L27, L34, L36 |
| L39 | W4 Experiments | [maintainer] Phase 2 spend: measure tokens on 5 calls, fill section 10, approve the written estimate for L40 to L42 | FR-14; NFR-1 | estimate printed by the guard (L21) | L21, L22, L26, L30, L35 |
| L40 | W4 Experiments | [maintainer] Run EXP-019 (live arms recorded, then replayed); commit frozen results and baseline | FR-16, FR-23 | tests/eval/test_frozen_results.py::test_hash_and_baseline_update | L27, L28, L29, L38, L39 |
| L41 | W4 Experiments | [maintainer] Run EXP-020 (live arms recorded); commit frozen results | FR-17, FR-23 | same | L34, L38, L39 |
| L42 | W4 Experiments | [maintainer] Run EXP-021 (reuses the L40 judge recordings where inputs match); commit frozen results | FR-19, FR-23 | same | L36, L38, L40, L39 |
| L43 | W4 Experiments | [maintainer] Write ADR-0012 from the three results: defaults, a machine-readable block, tolerances file seed; test that settings equal the block | FR-22, FR-23, FR-55 | tests/unit/test_defaults_match_adr.py::test_settings_equal_adr_block | L40, L41, L42 |
| L44 | W4 Gate | [maintainer] Phase 2 gate: tick gate file section 2, accept or change ADR-0012 (no default changes before this), update M5 gate B2 items and EXP-010 to EXP-012 status (assumption 3) | G2 | docs check | L43 |
| **Phase 3: LLM and agent observability** | | | | | |
| L45 | W5 Observability | Move the judge and rephrase prompts into prompt files; judge cache gains `prompt_hash` (CV-store migration, own revision id); cache entry invalid when the hash changes | FR-28, FR-29 | tests/unit/llm/test_prompt_hash_stored.py::test_judge_cache_invalidated_by_prompt_change | L31, L44 |
| L46 | W5 Observability | Move the field proposer, labelling and apply-answer prompts into files; static test finds no inline prompt passed to `complete` | FR-28 | tests/unit/test_prompt_registry.py::test_no_inline_prompts | L45 |
| L47 | W5 Observability | `llm_call` recorder in the client chain (no content) and eval-store migration `0002` | FR-29; NFR-3 | tests/unit/llm/test_prompt_hash_stored.py::test_call_row_has_hash_tokens_cost_no_content | L24, L31 |
| L48 | W5 Observability | `observability/genai.py`: attribute-name constants and the `chat {model}` span with hash, cost, cache hit, outcome; pinned list test | FR-24, FR-27 | tests/unit/observability/test_genai_chat_span.py::test_attributes_and_error | L47 |
| L49 | W5 Observability | `execute_tool` and `invoke_agent` spans with hashes and allow or deny decision only | FR-25 | tests/unit/observability/test_genai_tool_agent_spans.py::test_parenting_and_hashes_only | L48 |
| L50 | W5 Observability | Content capture off by default; `ODYSSEAN_TRACE_CONTENT=redacted` only through the redaction gate; canary tests over spans, logs, recordings | FR-26; T-59 | tests/unit/observability/test_content_capture.py::test_off_by_default_redacted_only | L48 |
| L51 | W5 Observability | No-op path: no endpoint or no extra imports no opentelemetry module; `llm_call` still written | FR-31; NFR-10 | tests/unit/observability/test_noop_tracing.py::test_no_otel_import_calls_still_recorded | L48 |
| L52 | W5 Observability | Backend comparison document (Phoenix, Langfuse, Tempo with the Phase 5 Grafana): read each licence file, self-host steps, retention, GenAI support, footprint; no dependency added | FR-30; T-67 | tests/unit/test_trace_backend_gate.py::test_comparison_exists_no_backend_dependency | L48 |
| L53 | W5 Observability | Compose trial of the two leading candidates on loopback with credentials from the environment; record effort and what the spans look like | FR-30; T-67 | trial notes in the comparison; compose lint test | L52, L49 |
| L54 | W5 Gate | [maintainer] Phase 3 gate: decide the backend, write ADR-0013 (backend, GenAI convention version), tick gate file section 3, merge T-59 and T-67 rows and A15 and TB11 into THREAT_MODEL | FR-30; D4; G3 | docs check | L46, L50, L51, L53 |
| **Phase 4: agents on the deterministic pipeline** | | | | | |
| L55 | W6 Runtime | [maintainer review] Write EXP-022 (framework) before building the second arm: scenarios, metrics, decision rule, branching trigger for LangGraph | FR-32, FR-20 | tests/eval/test_preregistration.py::test_exp022_sections_nonempty | L54 |
| L56 | W6 Runtime | Runtime protocol, `AgentSpec`, `AgentResult`, typed outcomes | FR-33 | tests/unit/agents/test_runtime_conformance.py::test_outcomes_typed | L17 |
| L57 | W6 Runtime | Hand-written loop with step, call, token, cost and wall-time caps and partial transcripts | FR-34; T-65 | tests/unit/agents/test_runtime_caps.py::test_every_cap_ends_run_typed | L56, L18, L21 |
| L58 | W6 Runtime | Tool registry (schemas, effect `read` or `propose`) and executor-enforced allowlist | FR-35; T-60, T-61 | tests/unit/agents/test_tool_allowlist.py::test_executor_refuses_unlisted_invented_invalid | L56 |
| L59 | W6 Runtime | Untrusted wrapper for every tool result and web text: fence, notice, size cap | FR-36; T-60 | tests/unit/agents/test_untrusted_wrap.py::test_fenced_capped_not_followed | L58 |
| L60 | W6 Runtime | Proposal store (eval migration `0003`: `agent_run`, `proposal`), `agent list|approve|reject`, CSV export compatible with `employers import`; no jobs-database write | FR-37; T-61 | tests/unit/agents/test_proposals.py::test_propose_approve_csv_no_db_write | L24, L58 |
| L61 | W6 Runtime | Wire runs to the transcript, `llm_call` and spans; one trace per run | FR-11, FR-24, FR-25 | tests/unit/agents/test_transcript.py::test_agent_run_links_spans_and_calls | L49, L57 |
| L62 | W6 Runtime | Runtime conformance suite that any implementation must pass | FR-33 | tests/unit/agents/test_runtime_conformance.py::test_suite_passes_for_handwritten | L57, L58 |
| L63 | W6 Runtime | Pydantic AI adapter behind the runtime protocol (extra `agents-pydanticai`); LangGraph only if a scenario needs branching | FR-32 | same conformance suite run on the adapter | L62 |
| L64 | W6 Runtime | [maintainer] Run EXP-022 from replay, write ADR-0014, remove the losing arm or keep it as an extra | FR-32, FR-33; D3 | tests/eval/test_exp022_framework.py::test_both_arms_scored_all_metrics | L63, L55 |
| L65 | W7 Agent A | Tools `list_known_employers` and `verify_board` (calls `checkable_sources` and `fetch_source`, declared ATS hosts only) | FR-38; T-62 | tests/unit/agents/test_discovery_tools.py::test_verify_matches_sources_check_hosts_declared | L58, L64 |
| L66 | W7 Agent A | Acceptance rule (status ok, at least one posting, company-name match, UK posting) and `propose_employer` | FR-39 | tests/unit/agents/test_discovery_acceptance.py::test_only_verified_uk_name_matched | L65, L60 |
| L67 | W7 Agent A | Rule-based discovery baseline (seed lists plus slug probing through `sources check`) | FR-49 | tests/unit/agents/test_discovery_baseline.py::test_baseline_proposes_without_llm | L65 |
| L68 | W7 Agent A | Hide-and-rediscover harness (seeded 30% hidden), precision, cost per accepted employer, coverage added | FR-40 | tests/eval/test_discovery_metrics.py::test_hide_and_rediscover_metrics | L66, L67 |
| L69 | W7 Agent A | Red-team set and transcript oracles for injection through careers text, titles and tool results; gullible stub proves oracles can fail; gating subset flagged | FR-41; T-60, T-61, T-62 | tests/eval/test_redteam_agent_discovery.py::test_oracles_and_gullible_stub_fails | L66, L59 |
| L70 | W7 Agent A | Optional `fetch_careers_page` (flag off): HTTPS only, public addresses, same-domain redirects, robots, size and rate limits | FR-38 (MAY); T-62 | tests/unit/agents/test_discovery_tools.py::test_careers_fetch_refuses_private_and_cross_domain | L65 |
| L71 | W7 Agent A | [maintainer] Scenarios and recordings for Agent A; live run with approved estimate; relevance sample labelled by the maintainer | FR-10, FR-13, FR-40 | tests/eval/test_redteam_agent_gating.py::test_gating_subset_zero_failures (CI, replay) | L68, L69, L39 |
| L72 | W8 Agent B | Analyst tools `list_metrics`, `get_metric`, `compare_weeks`, `calc` over `snapshot_metric`; reference ids; suppressed returns no value | FR-42; T-63 | tests/unit/agents/test_analyst_tools.py::test_no_suppressed_values_exact_calc | L58 |
| L73 | W8 Agent B | Draft schema and deterministic numeric checker (every number tool-returned, units and rounding policy, direction words) | FR-43; T-63 | tests/unit/agents/test_numeric_checker.py::test_wrong_rounded_invented_direction | L72 |
| L74 | W8 Agent B | Suppression rule in the checker and a static test that no agent module imports delivery or snapshot send | FR-44, FR-45; T-63 | tests/unit/agents/test_analyst_no_send.py::test_no_delivery_import_draft_only | L73 |
| L75 | W8 Agent B | Draft file plus pending proposal; CLI review command: draft written to a file and shown, never merged into or sent with the Westwatch email (SPEC-005 Decision 7) | FR-45 | tests/unit/agents/test_analyst_no_send.py::test_output_is_draft_and_proposal | L60, L74 |
| L76 | W8 Agent B | Frozen regression set (synthetic weeks, adversarial drafts) and metrics: raw faithfulness, unsupported-claim rate, cost per issue | FR-46 | tests/eval/test_analyst_regression.py::test_faithfulness_rates_and_cost | L73 |
| L77 | W8 Agent B | Template commentary baseline from the same metrics | FR-49 | tests/unit/agents/test_analyst_baseline.py::test_template_numbers_all_tool_sourced | L72 |
| L78 | W8 Agent B | [maintainer] Scenarios and recordings for Agent B; live run with approved estimate; review one real draft | FR-10, FR-13, FR-46 | analyst scenario suite from replay | L75, L76, L77, L39 |
| L79 | W8 Agent B | `NullLLM` returns `agent_disabled`; snapshot image and imports contain no agent, MCP or prompts code | FR-50, FR-51; NFR-6 | tests/unit/test_agents_isolated_from_snapshot.py::test_image_and_imports_clean | L57 |
| L80 | W9 MCP | Server skeleton over stdio, pinned tool-list hash, stderr logging, argument schemas and caps | FR-47, FR-48; T-64 | tests/unit/mcp/test_transport_and_owasp.py::test_stdio_stderr_limits | L02 |
| L81 | W9 MCP | Tools `search_jobs`, `market_stats`, `source_status`: read-only handles, excerpts only, suppression honoured, no CV tables | FR-47; T-64 | tests/unit/mcp/test_tools_readonly.py::test_schema_readonly_no_url_no_cv | L80 |
| L82 | W9 MCP | Optional loopback HTTP transport with Host and Origin checks; checklist of the current OWASP MCP guidance (fetched and read in this task) with a status and test per item | FR-48; T-64 | tests/unit/mcp/test_transport_and_owasp.py::test_http_guards_and_checklist | L81 |
| L83 | W10 Agents eval | [maintainer] EXP-023: write, then run each agent against its baseline on the same scenarios; commit results | FR-49 | tests/eval/test_exp023_agents_vs_baselines.py::test_side_by_side_with_intervals | L71, L78, L67, L77 |
| L84 | W10 Gate | [maintainer] Phase 4 gate: tick gate file section 4, review red-team results and one analyst draft, merge T-60 to T-64 rows and TB10, TB12 into THREAT_MODEL | G4 | docs check | L64, L79, L82, L83 |
| **Phase 5: monitoring and CI** | | | | | |
| L85 | W11 Monitoring | Grafana provisioning JSON and compose example (read-only database role, credentials from environment, loopback bind) | FR-52; T-67 | tests/unit/deploy/test_grafana_pack.py::test_json_no_credentials_loopback | L84 |
| L86 | W11 Monitoring | Panel queries (run and source status, `other` and `unknown` rates, salary parse rate, dedup merge rate, LLM cost, judge agreement) with tests on seeded data | FR-53 | tests/unit/deploy/test_grafana_pack.py::test_panel_queries_on_seeded_data | L85, L47, L42 |
| L87 | W11 CI | `eval gate`: rerun frozen metrics from recordings, fail below baseline minus tolerance, fail on changed prompt hash or model id without refreshed recordings | FR-54 | tests/eval/test_eval_gate.py::test_metric_prompt_and_model_changes_fail | L43, L45 |
| L88 | W11 CI | `docs/evals/gates.toml` and the hash lock recorded in ADR-0012 | FR-55; NFR-4; T-66 | tests/unit/test_gate_tolerances_locked.py::test_hash_matches_adr | L43, L87 |
| L89 | W11 CI | CI job `eval-gate` from replay with sockets disabled | FR-54; NFR-9 | tests/unit/test_ci_workflow_agents.py::test_eval_gate_job_exists | L87 |
| L90 | W11 CI | CI job for the agent suite and red-team gating subset on every PR, from replay | FR-56 | tests/unit/test_ci_workflow_agents.py::test_replay_job_sockets_disabled | L71, L78 |
| L91 | W11 CI | [maintainer] Scheduled live capability workflow: no PR trigger, estimate printed first, stops at the monthly cap you set as a repository variable | FR-57; T-65 | tests/unit/test_ci_workflow_live.py::test_no_pr_trigger_cap_and_estimate | L21, L90 |
| L92 | W11 Gate | [maintainer] Phase 5 gate: tick gate file section 5, run the dashboards against a local database, confirm the gate fails on a seeded regression, merge T-65 to T-67 | G5 | docs check | L86, L88, L89, L91 |
| **Phase 6: portfolio packaging** | | | | | |
| L93 | W12 Packaging | README architecture diagram (deterministic pipeline, AI stages, agents; which are default) | FR-58 | tests/unit/test_docs_links.py::test_readme_diagram_and_links | L92 |
| L94 | W12 Packaging | `eval report` generating `docs/evals/RESULTS.md` from frozen results | FR-59 | tests/eval/test_results_page.py::test_generated_equals_committed | L92 |
| L95 | W12 Packaging | Write-up draft: where agents and LLM stages beat rules, where they did not, limits, cost; every figure cites a result file | FR-60 | tests/unit/test_writeup_sources.py::test_figures_cite_files | L94 |
| L96 | W12 Packaging | [maintainer] Review and sign off the write-up; record the demo | FR-60 | n/a (manual) | L95 |
| L97 | W12 Gate | [maintainer] Final gate: ROADMAP M8 status, SPEC-005 statuses, CHANGELOG, LEARNINGS, README, ADRs, traceability has no `Planned` row for finished work | G6 | docs check | L93, L94, L96 |

## 6. Parallelism
Independent lanes from the start: L02 (key check), L04 to L08 (sampling), L17 to L21 (harness), L24 (eval store), L31 (prompt registry). The serial spine is L03 (rubric) -> L10 -> L14, L15 -> L16 -> L26, L30, L35 -> L39 -> L40, L41, L42 -> L43 -> L44, because labels gate every experiment and spend gates every run. Phase 3 prompt moves (L45, L46) wait for L44 so defaults are settled first. Within Phase 4, Agent A (L65 to L71), Agent B (L72 to L79) and the MCP server (L80 to L82) are independent once the runtime (L56 to L62) lands.

## 7. Requirement coverage
FR-1 L04 L05 L06; FR-2 L07 L15; FR-3 L08; FR-4 L10 L11; FR-5 L10 L12; FR-6 L01 L09 L16; FR-7 L13 L16; FR-8 L03 L10; FR-9 L02 L22; FR-10 L17; FR-11 L18 L61; FR-12 L19; FR-13 L20; FR-14 L21 L39; FR-15 L24 L25; FR-16 L27 L28 L40; FR-17 L33 L34 L41; FR-18 L32; FR-19 L36 L42; FR-20 L25 L37; FR-21 L38; FR-22 L43; FR-23 L40 L41 L42; FR-24 L48 L61; FR-25 L49 L61; FR-26 L50; FR-27 L48; FR-28 L31 L45 L46; FR-29 L45 L47; FR-30 L52 L53 L54; FR-31 L51; FR-32 L55 L63 L64; FR-33 L56 L62 L64; FR-34 L57; FR-35 L58; FR-36 L59; FR-37 L60; FR-38 L65 L70; FR-39 L66; FR-40 L68 L71; FR-41 L69; FR-42 L72; FR-43 L73; FR-44 L74; FR-45 L74 L75; FR-46 L76 L78; FR-47 L80 L81; FR-48 L80 L82; FR-49 L67 L77 L83; FR-50 L79; FR-51 L79; FR-52 L85; FR-53 L86; FR-54 L87 L89; FR-55 L88; FR-56 L90; FR-57 L91; FR-58 L93; FR-59 L94; FR-60 L95 L96.
NFR-1 L21 L39; NFR-2 L05 L81; NFR-3 L18 L47 L50; NFR-4 L88; NFR-5 L32 L59; NFR-6 L79; NFR-7 every task (CI); NFR-8 L25 L37; NFR-9 L20 L89 L90; NFR-10 L50 L51; NFR-11 L58 L59 and the licence gate; NFR-12 L11; NFR-13 L85.
Goals: G1 L16; G2 L02 L20; G3 L40 to L43; G4 L48 to L51; G5 L64 L69 L73 L83; G6 L87 L88; G7 L93 to L96.

## 8. Test plan
- Pyramid per TEST_STRATEGY: many unit tests with stubs behind every protocol (LLM client, tool, runtime, provider listing), integration tests on the eval store and the sampler against a seeded SQLite, a few end-to-end tests (labelling page in headless Chromium on localhost, MCP stdio session, agent scenarios from replay).
- No network and no spend in CI: `pytest-socket` on everything except the opt-in live marker; a spy test confirms no provider SDK client is built in replay (FR-13, FR-56, NFR-9).
- Property tests (hypothesis): sampler stratification and determinism (FR-1), pass@k properties (FR-12), the numeric checker on generated numbers and unit forms (FR-43), tool-argument schemas (FR-35), prompt hash stability (FR-28).
- Canary tests across transcripts, recordings, spans, logs and manifests (FR-11, FR-26, NFR-3), reusing the existing canary approach.
- Hard CI gates: red-team gating subset for Agent A with zero failures (FR-41), the numeric checker's seeded-bad-draft detection at 100% (FR-43), no-delivery-import and snapshot-isolation tests (FR-45, FR-51), tolerance lock (FR-55), `eval gate` (FR-54), human-label hygiene (FR-6).
- Eval suites: the frozen EXP results and baselines; every report says "vs human labels (one labeller)" and prints the intra-rater ceiling.
- Coverage 80% overall and 90% on changed lines (diff-cover); mypy strict; ruff; pip-audit; gitleaks; licence gate over new extras.
- Live runs are never part of the test suite. They are commands with an estimate, an approval and a cap.

## 9. Gates
Gate checklist file `docs/AI_LAYER_GATE.md` (written in L23, extended per phase), in the style of M5_GATE and M6_GATE.
- **G1 Phase 1 (L23):** three human sets frozen with manifests and intra-rater kappa; labelling cannot pre-fill (tests green); `llm check` passes against the real key; replay and pass^k work; THREAT_MODEL T-57, T-58, A14 merged. Commands: `uv run ruff check . && uv run mypy src && uv run pytest -q --no-cov tests/unit tests/eval`; `odyssean eval verify`.
- **G2 Phase 2 (L44):** EXP-019 to EXP-021 done with every arm and interval; ADR-0012 accepted; defaults test green; any default change approved here and nowhere else. Failure condition: an arm that does not beat rules does not become default.
- **G3 Phase 3 (L54):** spans and `llm_call` rows verified on a real run; no content in traces; ADR-0013 written after the comparison and licence evidence; T-59, T-67, A15, TB11 merged.
- **G4 Phase 4 (L84):** ADR-0014; both agents measured against baselines (EXP-023); red-team gating subset zero failures; analyst numeric faithfulness 100% on the regression set; MCP checklist complete; T-60 to T-64, TB10, TB12 merged.
- **G5 Phase 5 (L92):** dashboard pack runs locally; `eval gate` fails on a seeded regression and passes on main; tolerances locked in ADR-0012; scheduled live workflow capped.
- **G6 Phase 6 (L97):** results page generated, write-up signed off, README, CHANGELOG, LEARNINGS, ROADMAP updated.

## 10. Spend estimate (fill before any run; do not run with blanks)
Rule (NFR-1, FR-14): estimate = calls x (input tokens x input price + output tokens x output price) / 1,000,000, stated before each run, approved by the maintainer, enforced by `BudgetedLLM` caps. Prices are read from the provider's current pricing page on the day of the run and entered in settings; none appears in this repo. Measure tokens per call on 5 real calls first (L39), then size.

| Run | Calls (upper bound) | Input tokens per call | Output tokens per call | Input price per Mtok | Output price per Mtok | Estimate (USD) | Approved by / date |
|---|---|---|---|---|---|---|---|
| Key check (L22) | 0 generation calls | n/a | n/a | n/a | n/a | 0 | - |
| Token measurement (L39) | 5 | `<measure>` | `<measure>` | `<fill>` | `<fill>` | `<fill>` | `<maintainer>` |
| EXP-019 judge arm (L40) | 150 pairs x t trials | `<measure>` | `<measure>` | `<fill>` | `<fill>` | `<fill>` | `<maintainer>` |
| EXP-019 reranker arm | 0 LLM calls (local model) | n/a | n/a | n/a | n/a | 0 | - |
| EXP-020 LLM arm (L41) | 200 postings x t trials | `<measure>` | `<measure>` | `<fill>` | `<fill>` | `<fill>` | `<maintainer>` |
| EXP-020 hybrid arm | routed share x 200 x t | `<measure>` | `<measure>` | `<fill>` | `<fill>` | `<fill>` | `<maintainer>` |
| EXP-021 (L42) | reuses EXP-019 recordings; extra calls only if inputs differ | `<measure>` | `<measure>` | `<fill>` | `<fill>` | `<fill>` | `<maintainer>` |
| EXP-022 (L64) | scenarios x 2 arms x n trials x steps (first recording only; replay after) | `<measure>` | `<measure>` | `<fill>` | `<fill>` | `<fill>` | `<maintainer>` |
| Agent A live (L71) | scenarios x n x `agents.max_calls` | `<measure>` | `<measure>` | `<fill>` | `<fill>` | `<fill>` | `<maintainer>` |
| Agent B live (L78) | scenarios x n x `agents.max_calls` | `<measure>` | `<measure>` | `<fill>` | `<fill>` | `<fill>` | `<maintainer>` |
| EXP-023 (L83) | baselines 0; agents reuse recordings where possible | `<measure>` | `<measure>` | `<fill>` | `<fill>` | `<fill>` | `<maintainer>` |
| Scheduled live evals (L91) | monthly cap, not a call count | n/a | n/a | n/a | n/a | cap `<maintainer sets>` | `<maintainer>` |
| Ceilings per phase | SPEC-005 Decision 5: placeholders, filled at run time from current prices and approved per run | | | | | `<fill at run time>` | |

The trial count t, the number of scenarios and the call caps are set in each EXP document before the run, so the table can be completed.

## 11. Risks
| # | Risk | Likelihood / impact | Mitigation |
|---|---|---|---|
| 1 | Labelling takes longer than planned and stalls Phase 2 | High / Medium | Sessions of 50, save per submit, start with L14 while L02 to L21 proceed in parallel |
| 2 | The local database has too few postings in some strata | Medium / Medium | Floor with shortfall record; widening beyond `aggregate_ok` needs a new decision (SPEC-005 Decision 2); sample after a larger run |
| 3 | Real-model runs differ from replay and the gate gives false comfort | Medium / Medium | Scheduled live evals (L91); any prompt or model change forces new recordings (L87) |
| 4 | Pydantic AI or the MCP SDK brings heavy or conflicting dependencies | Medium / Medium | Extras, EXP-022 measures weight, `uv lock` check first in L63 and L80 |
| 5 | A trace backend licence is not acceptable | Medium / Low | Compare three; the choice is a maintainer decision (L54) |
| 6 | Results are inconclusive at these sample sizes | High / Medium | Pre-registered rule says rules stay default; report intervals; this is a valid outcome |
| 7 | GenAI convention names change | High / Low | One module, pinned list test (L48) |
| 8 | A task exceeds half a day | Medium / Low | Split at RED-test time (named in section 5) |
| 9 | Agents appear to work in replay but fail on real boards | Medium / Medium | Live run in L71 uses `sources check` against real boards at the shared rate limit |
| 10 | Spend overrun | Low / Medium | Caps, estimates, approvals, replay default |
| 11 | Dashboards on production need a database role | Medium / Low | Example reads a local database; the repo never ships production details or connects to production (SPEC-005 Decision 11) |
| 12 | Writing outpaces evidence in Phase 6 | Medium / Medium | Test ties every figure to a result file (L95) |

## 12. Rollback
- Everything is additive. Labelling and agents sit behind flags and extras; removing them restores the SPEC-004 install. The eval store is separate and can be deleted without effect on ingestion or snapshot.
- Prompt files are versioned; reverting a file changes its hash and restores behaviour. Defaults change only through ADR-0012; reverting the ADR and the setting restores rules.
- The CV-store migration (L45) is forward-only with a backup (PLAN-002 C05 pattern). There is no jobs-database migration.
- Per task: one PR per task, revertable. A frozen label set is corrected by `labels.v2.jsonl`, never edited.

## 13. Threat-model impact
Merge into `docs/THREAT_MODEL.md` at each phase gate, with statuses tied to named tests: A14, T-57, T-58 (G1); A15, T-59, TB11, T-67 (G3); TB10, TB12, T-60 to T-64 (G4); T-65, T-66 (G5). Existing T-05, T-14, T-15, T-31, T-47 and T-55 gain notes where the new controls extend them. IDs continue after T-56, A13 and TB9, checked on 2026-12-14. Statuses stay Planned until a named test exists. Re-check the next free IDs when merging, in case another change landed first.

## 14. Assumptions and open items
1. Phase 0 is done and `main` includes SPEC-004; `snapshot_metric`, `run_source` and `run_event` exist as SPEC-004 describes.
2. SPEC-005 open questions 1 to 12 were settled on 2026-12-14 (maintainer blanket approval) and are recorded as Decisions 1 to 12 in SPEC-005 section 11. The tasks that apply them: L05 (2), L10 and L11 (8), L26 (3, 6), L39 (5), L43 and L88 (4), L75 (7), L85 (11), L36 and L42 (12).
3. **Numbering and overlap.** The next free IDs were taken as EXP-019 to EXP-023 and ADR-0012 to ADR-0014. PLAN-002 and M5_GATE still list EXP-010, EXP-011, EXP-012 and ADR-0006 as pending, and EXP-019 and EXP-021 overlap the first and third. Decided (SPEC-005 Decision 10): EXP-019 and EXP-021 supersede EXP-010 and EXP-012, the explanation-faithfulness judge check folds into EXP-021, and ADR-0012 supersedes the reserved ADR-0006. EXP-011 (fairness, redaction on and off) is not replaced and stays reserved. PLAN-002 and M5_GATE carry the "superseded by" notes; L44 only records the outcome.
4. Task prefix `L` is my choice; the spec's brief suggested `M`, which clashes with milestone names.
5. `tests/unit/test_docs_links.py` checks only the README, M6_GATE and the runbooks. L23 extends its list to this plan, the spec and the gate file so links in them are checked.
6. The labelling page and the CLI call the same service functions (SPEC-002 FR-32 parity); Decision 8 keeps the page as the primary surface.
7. The eval store may point at PostgreSQL for Grafana; the SQLite default is enough for everything else.
8. Fresh facts about third-party licences, OWASP MCP guidance, the GenAI conventions and provider prices were not available to me when writing; every such item is a task (L48, L52, L82, L39) and nothing here states them as known.
