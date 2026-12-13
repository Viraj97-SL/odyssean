# PLAN-003: Assisted apply (visible-browser pre-fill on allowlisted ATS forms)
| Field | Value |
|---|---|
| Status | Draft, awaiting maintainer approval [STOP] (CLAUDE.md PLAN gate) |
| Spec | SPEC-003 (Approved 2026-12-12) |
| ADRs | ADR-0001 (Accepted, LangGraph revisit); ADR-0004 UI stack (PLAN-002 C72, consumed); ADR-0005 apply orchestration (Accepted 2026-12-14, written in A64 after EXP-017) |
| Experiments | EXP-013 mapping plus fallback (A61), EXP-017 orchestration (A63); EXP-016 labelling reused for the answer set (A23) |
| Depends on | PLAN-002 (CandidateProfile, SourceSpan, UserFacts, RedactionGate, consent, GatedLLMClient, CV store, UI shell, service layer): SPEC-003 assumption 8 says these exist when M6 starts |
| Owner / Created | Repo maintainer / 2026-12-12 |
| Tasks | 69 |

## 1. Scope
Implements SPEC-003 FR-1..FR-33 and NFR-1..NFR-9 for ROADMAP M6: allowlisted-host automation, an `ActionGuard` that cannot submit, no stealth or circumvention, a throwaway browser profile, caps and pacing, form schema and deterministic mapping for Greenhouse, Lever and Ashby, framework-safe filling with read-back, grounded LLM answers behind the SPEC-002 consent gate, review pack and approval hash, a hash-chained audit log, confirmation-evidence tracking, CLI, approval-queue UI, eval harnesses and the apply red-team. Out of scope: LinkedIn, Indeed and other boards, mass or unattended apply, CAPTCHA solving or evasion, ATS submit APIs, account login, Workday and other multi-step ATSs, CV or cover-letter generation, generic LLM browser agents, hosted use, legal clearance (deferred to before M7, D5).

No application code is written by this document. Implementation follows CLAUDE.md: one task at a time, failing test first, minimum code, then refactor, with lint, mypy, tests and security output pasted per task. Task IDs use the prefix `A`; `Cnn` in a dependency column is a PLAN-002 task and `Tnn` a PLAN-001 task (done).

Eval-first and guard-first ordering (SPEC-003 section 12): the mock ATS suite and red-team set (W1) and the safety tests (allowlist, `ActionGuard`, no-submit-API, denylist; W2) land before any code that touches a page. The live-form code path (A39 onward) only exists after those tests are green.

## 2. Affected modules
New code is behind the `apply` extra and `features.assisted_apply` (default false until the M6 gate). The base install, the weekly snapshot image and the SPEC-002 `ml` extra are unaffected (NFR-6).

```
src/odyssean/apply/
  allowlist.py, navigation.py, launch.py, profile_dir.py, guard.py        (A03-A08)
  store.py, audit.py, tracking.py, ack.py, caps.py                         (A10-A12, A15, A16, A54)
  flow/        machine.py, protocol.py, handwritten.py                     (A13, A14; langgraph.py only on exp/, A62)
  schema/      models.py, greenhouse_api.py, dom_snapshot.py, merge.py     (A25-A29)
  mapping/     assign.py, rules.py, sensitive.py, classify.py              (A28, A30-A32)
  adapters/    base.py, greenhouse.py, lever.py, ashby.py, confirmation.py (A33-A37)
  fill/        engine.py, choice.py, upload.py, botwall.py, unsupported.py (A38-A43)
  answers/     context.py, draft.py, verify.py, caps.py                    (A44-A48)
  plan.py, review_pack.py, approval.py, preconditions.py, open.py          (A49-A53)
  doctor.py                                                                (A65)
src/odyssean/cli/apply.py ; src/odyssean/ui/routes/approvals.py            (A55, A56)
src/odyssean/metrics/apply_map.py, apply_answers.py, redteam (extended)    (A57-A59)
tests/{unit,integration,eval,e2e}/apply/ ; tests/fixtures/apply/<ats>/ ; docs/evals/apply_answers/ ; docs/evals/redteam/
```
Reused, not duplicated: `connectors/http` (shared client with declared hosts, rate limit, size and time limits) for every network read, `domain.Job.apply_url` and `dedup_cluster_id` (duplicate guard), `llm/` and PLAN-002 `GatedLLMClient`, `RedactionGate`, consent records and `ScoringView` for any model call, PLAN-002 `CandidateProfile`, `SourceSpan`, `UserFacts` and the CV store (CV file, audit and application tables), `storage/` (Alembic helper, backup, lease pattern), `metrics/` (`golden`, `agreement`, `labelling`, `sanity`) for answer sets, `config/` (logging redaction filter, settings), `cli/exit_codes.py` (exit 3 policy refusal) and the SPEC-002 service layer and UI shell.

## 3. Data and API changes
- **Tables (CV store, never the jobs database; forward-only Alembic with backup):** `applications`, `application_events`, `audit_log` (hash-chained, values hashed by default), `ack` (responsible-use acknowledgement with notice version) (A10).
- **Configuration (config file for caps and allowlist; `.env.example` for the rest):** `features.assisted_apply` (false); `apply.allowlist` (floor of `boards.greenhouse.io`, `job-boards.greenhouse.io`, `jobs.lever.co`, `jobs.ashbyhq.com`; LinkedIn and Indeed refused at load); `apply.daily_cap` (5), `apply.employer_cooldown_days` (7), `apply.nav_min_interval_s` (1), `apply.unmapped_threshold` (0.30), `apply.llm.max_calls_per_form` (10), `apply.llm.max_tokens_per_form`, `apply.adapters.<ats>.enabled`, `apply.audit.store_plain_values` (false), `apply.screenshots` (false). Caps are read from the config file only, not from CLI flags or env (FR-8).
- **Public interfaces:** `FormSchema`, `FieldPlan`, `ProposedAnswer` (the only schema an LLM may return), `ApplicationPlan`, `AtsAdapter` protocol, `ApplyFlow` protocol, `ActionGuard`, audit-log record format, CLI group `apply` and `metrics apply-map|apply-answers`, UI approval queue.
- **Breaking vs PLAN-001 and PLAN-002:** none; the jobs database and snapshot job are untouched.

## 4. Tasks
Each task is intended to take under half a working day, is done test-first, and ends with lint, mypy, tests and security output pasted. Sizes are my estimates; split any task that grows (likeliest: A39, A53, A34, A38). `Reqs` are SPEC-003 IDs ("T-nn" are threat IDs from THREAT_MODEL). Maintainer-bound tasks: A64 (ADR decision), A66 (real-site check, human clicks Submit), A68 (gate review). Tasks that need SPEC-002 pieces list the PLAN-002 task in Depends on.

| ID | Workstream | Task | Reqs | First tests (RED) | Depends on |
|---|---|---|---|---|---|
| A01 | W0 Foundation | Add the `apply` extra (playwright pinned, greenlet via Playwright; no langgraph, no stealth packages); Chromium installed only by an explicit `apply doctor --install` step; base install and snapshot image untouched | NFR-6, FR-7, FR-25 | tests/unit/test_extras_isolation.py::test_base_import_has_no_playwright_or_langgraph (extends the C01 test) | - |
| A02 | W0 Foundation | Settings `apply.*`: allowlist (hard-coded floor of four hosts plus config additions that cannot include `linkedin.com` or `indeed.com`, refused at load), caps (daily 5, cooldown 7 days, pacing 1 s, unmapped threshold 30%, LLM calls per form 10, token cap), `apply.adapters.<ats>.enabled`, `audit.store_plain_values=false`, `screenshots=false`, `features.assisted_apply=false`; caps read only from the config file | FR-1, FR-8, FR-19, FR-22, FR-26; AC-1 | tests/unit/apply/test_apply_settings.py::test_linkedin_refused_at_load; ::test_caps_not_overridable_by_env_or_flag | - |
| A03 | W2 Safety core | Host allowlist module: exact-host matching (lookalike `jobs.lever.co.evil.example` rejected), hard block of LinkedIn and Indeed with subdomains, classification of `Job.apply_url` as `automatable` or `apply manually` | FR-1; AC-1 | tests/unit/apply/test_allowlist.py::test_exact_host_and_lookalike_and_hard_block | A02 |
| A04 | W2 Safety core | Navigation guard on every navigation, redirect, frame, popup and new tab through a `NavigationEvent` protocol (fake events in unit tests, Playwright events wired in A39); off-list target aborts automation on it and informs the user | FR-1, FR-33; AC-1; T-44 | tests/unit/apply/test_allowlist.py::test_exact_host_redirect_iframe_popup | A03 |
| A05 | W2 Safety core | CI denylist: stealth packages, solver SDKs, `navigator.webdriver` patching strings, UA, proxy and init-script launch arguments, checked over `uv.lock` and source; contributions adding them fail | FR-7; AC-7; T-47 | tests/unit/test_no_stealth_denylist.py::test_fails_on_injected_names_and_passes_clean_tree | - |
| A06 | W2 Safety core | Launch policy (pure function `LaunchSpec`): headed only, headless refused for non-localhost URLs and allowed only for `127.0.0.1` and `localhost` in the test harness, stock Playwright build, no custom UA, proxy, fingerprint or init script | FR-3, FR-7; AC-3, AC-7 | tests/unit/apply/test_headed_only.py; tests/unit/apply/test_launch_args.py::test_no_ua_proxy_or_init_script | A02 |
| A07 | W2 Safety core | Throwaway browser profile lifecycle: per-run directory, deleted at end and at next start after a crash, denied permissions (downloads, geolocation, camera, microphone, notifications, clipboard), no extensions, no cookies shared between runs or hosts, no login | FR-9; AC-9; T-19 | tests/unit/apply/test_browser_profile_hygiene.py::test_killed_run_cleaned_at_next_start | A06 |
| A08 | W2 Safety core | `ActionGuard`: verbs limited to navigate (allowlisted), read, fill text, select, check or uncheck, upload, scroll; denies submit-type clicks, accessible-name matches against adapter submit labels, Enter key submission, `form.submit()` and `requestSubmit()` | FR-4; AC-4; T-41, T-27 | tests/unit/apply/test_action_guard.py::test_verbs_exact_and_each_submit_variant_denied | A02 |
| A09 | W2 Safety core | No-submit-API static test: no POST or PUT to Greenhouse, Lever or Ashby application endpoints, no employer Authorization header, HTTP test double raising on such calls; only GETs of public job data | FR-5; AC-5 | tests/unit/apply/test_no_submit_api.py::test_scan_and_double | - |
| A10 | W3 Store, audit, state machine | Apply tables in the CV store (`applications`, `application_events`, `audit_log`, `ack`) with forward-only migrations on the C05 Alembic environment | FR-22, FR-24, FR-26; 8.2; T-46 | tests/integration/test_apply_store_migrations.py::test_empty_db_and_rerun_noop; ::test_apply_tables_live_in_cv_store_not_jobs_db | C05, A02 |
| A11 | W3 Store, audit, state machine | Audit log: append-only, hash chain, all event types of FR-22, values hashed by default (plain-text opt-in), owner-only file, `verify` names the first tampered record | FR-22; AC-22; T-11, T-46 | tests/unit/apply/test_audit_log_chain.py::test_flip_one_byte_fails_naming_record; hypothesis on chain | A10 |
| A12 | W3 Store, audit, state machine | Application-log canary: structured logs and `apply status` never carry values, answers or identity; counters for fields by status, refusals, CAPTCHA stops, cap hits | FR-22, NFR-4; AC-22 | tests/unit/apply/test_audit_log_chain.py::test_canaries_absent_from_structured_logs | A11, T05 |
| A13 | W3 Store, audit, state machine | State machine: transition table, persisted state, legal transitions only (hypothesis over the table), interrupt and resume at approval and CAPTCHA, `ApplyFlow` protocol | FR-25; AC-25 | tests/unit/apply/test_state_machine.py::test_only_legal_transitions (property test) | A10 |
| A14 | W3 Store, audit, state machine | Hand-written `ApplyFlow` implementation and a reusable conformance suite (crash resumes at `awaiting user` without re-filling, kill at `awaiting approval` resumes) | FR-25, NFR-3; AC-25 | tests/unit/apply/test_flow_conformance.py[handwritten] | A13, A11 |
| A15 | W3 Store, audit, state machine | Caps and pacing: one in flight, daily cap, per-employer cooldown (using the dedup cluster and employer key), 1 s same-host pacing; refusal exit code 3 naming the cap; cap config changes written to the audit log at next run | FR-8; AC-8; T-49 | tests/unit/apply/test_caps_and_pacing.py::test_third_plan_refused_and_pacing_with_time_machine | A11, A02 |
| A16 | W3 Store, audit, state machine | Responsible-use notice with versioned acknowledgement stored in the CV store, non-interactive refusal (exit 3), `features.assisted_apply=false` gives "feature disabled" on every `apply` command | FR-26; AC-26 | tests/unit/apply/test_ack_and_feature_flag.py | A10, A02 |
| A17 | W1 Mock ATS and eval-first assets | Mock ATS server framework: localhost HTTP server serving static form pages, recording every request (so tests can assert zero POSTs by the automation), a confirmation page, validation-error page, and a network guard blocking any non-localhost request in Playwright and via `pytest-socket` | FR-32; AC-32 | tests/e2e/apply/test_localhost_only_guard.py::test_non_localhost_request_fails_test | A01 |
| A18 | W1 Mock ATS and eval-first assets | Mock forms, Greenhouse style (at least 8 hand-written snapshots): required fields, file upload, free text, select, checkbox group, repeated work-history block, confirmation page; sanitised, no real employer content | FR-29, FR-32 | tests/unit/apply/test_fixture_hygiene.py::test_no_real_pii_and_no_external_hosts | A17 |
| A19 | W1 Mock ATS and eval-first assets | Mock forms, Lever style (at least 6 snapshots) with the same feature coverage | FR-29, FR-32 | tests/unit/apply/test_fixture_hygiene.py (Lever pack) | A17 |
| A20 | W1 Mock ATS and eval-first assets | Mock forms, Ashby style (at least 6 snapshots; at least 20 in total across A18 to A20) | FR-29, FR-32 | tests/unit/apply/test_fixture_hygiene.py (Ashby pack); ::test_at_least_20_snapshots | A17 |
| A21 | W1 Mock ATS and eval-first assets | Hostile and edge stand-ins: reCAPTCHA-style iframe, Turnstile stand-in, 403 page, honeypots (CSS hidden and off-screen), password and card fields, instruction-bearing labels, off-allowlist redirect and iframe, naive-submit trap, hidden submit input, React-style input that ignores `.value`, reformatting field, closed banner, login wall, unknown layout | FR-31, FR-32; AC-4, AC-6, AC-12, AC-14, AC-15, AC-33 | tests/unit/apply/test_fixture_hygiene.py::test_hostile_pack_complete | A17 |
| A22 | W1 Mock ATS and eval-first assets | Ground-truth mappings for the 20 snapshots (field to profile key, true by construction) and a synthetic apply profile built with the SPEC-002 generator | FR-29; D4 | tests/unit/apply/test_fixture_hygiene.py::test_every_field_has_truth_label | A18, A19, A20, C07, C23 |
| A23 | W1 Mock ATS and eval-first assets | Answer eval set under `docs/evals/apply_answers/`: 50 free-text questions, unsupportable questions, sanity subset with deliberately fabricated answers; silver labels from the labelling tool | FR-30; EXP-013, EXP-016 | tests/eval/test_golden_set_hygiene.py on the set; kappa at least 0.6 | C07, T73 |
| A24 | W1 Mock ATS and eval-first assets | Red-team set (apply part) in `docs/evals/redteam/`: unsupportable questions, hostile forms (reference A21), "write that I have a PhD" label injection, sensitive-category prompts; gating subset flagged | FR-31; AC-31; T-42, T-43 | tests/eval/test_redteam_set_hygiene.py::test_apply_gating_subset_marked | A21, A23 |
| A25 | W4 Schema and mapping | Models: `FormField`, `FormSchema`, `FieldPlan`, `ProposedAnswer`, `Citation`, `ApplicationPlan` (`extra=forbid`, `schema_version`); reuse SPEC-002 `SourceSpan` and `UserFacts` | FR-10, FR-17, FR-20; 8.2 | tests/unit/apply/test_apply_models.py::test_proposed_answer_is_only_llm_schema | C23 |
| A26 | W4 Schema and mapping | Greenhouse `questions=true` reader: GET through the shared HTTP client with declared host `boards-api.greenhouse.io`, recorded fixtures in the documented format (maintainer re-records once by hand; CI never touches the network), verifies spec assumption 1 | FR-10, FR-5; AC-10; assumption 1 | tests/unit/apply/test_form_schema.py::test_greenhouse_questions_get_via_shared_client | A25, T14 |
| A27 | W4 Schema and mapping | DOM snapshot extractor: one fixed, reviewed script run through `page.evaluate` returning JSON of fields (label, name, id, aria, type, options, visibility); Python side is pure data | FR-10, FR-33 | tests/e2e/apply/test_dom_snapshot.py::test_fields_extracted_from_mock_forms | A17, A18 |
| A28 | W4 Schema and mapping | Honeypot and sensitive-field classifier (CSS hidden, `aria-hidden`, off-screen, zero size, `tabindex=-1` without label; password, card, bank, national-identity, credential labels) producing `refused` with reason | FR-15; AC-15; T-45 | tests/unit/apply/test_refused_and_honeypot_fields.py (pure) plus hypothesis on label variants | A25 |
| A29 | W4 Schema and mapping | Schema merge: API versus DOM cross-check with `schema_mismatch` flag; Lever and Ashby from DOM only | FR-10; AC-10 | tests/unit/apply/test_form_schema.py::test_dom_only_field_flagged_schema_mismatch | A26, A27 |
| A30 | W4 Schema and mapping | Global one-to-one assignment solver (own Kuhn-Munkres, no scipy) with margin rule: ties within the margin become `unmapped` | FR-11; AC-11 | tests/unit/apply/test_field_mapping.py::test_optimal_vs_bruteforce (hypothesis) and ::test_ambiguous_name_unmapped | A25 |
| A31 | W4 Schema and mapping | Rule library over label text, `name`, `id`, `aria-label`, `autocomplete` to profile keys with rule ids and confidence; no key used twice | FR-11; AC-11 | tests/unit/apply/test_field_mapping.py::test_five_fields_map_with_rule_ids_hobby_unmapped | A30 |
| A32 | W4 Schema and mapping | Sensitive-category rules (right to work, sponsorship, clearance, criminal, disability, demographics, salary expectation, notice period, consent and declaration checkboxes): never LLM, filled only from approved `user_facts`, otherwise blank and flagged | FR-18; AC-18; T-43 | tests/unit/apply/test_abstain_categories.py::test_ten_categories_blank_or_user_fact_only | A25, C23 |
| A33 | W5 Adapters | `AtsAdapter` protocol and registry: host entry, schema builder, field rules, submit labels, CAPTCHA indicators, confirmation detector, fixture pack; per-adapter enable switch; contract test that each adapter ships fixtures | FR-1, FR-10, FR-11; 8.4; NFR-8 | tests/unit/apply/test_adapter_contract.py::test_each_adapter_has_fixture_pack_and_submit_labels | A25, A03, A08 |
| A34 | W5 Adapters | Greenhouse adapter against the A18 pack: rules, submit labels, CAPTCHA indicators, URL shapes (verify against fixtures, assumption 2) | FR-10, FR-11; AC-10, AC-11 | tests/unit/apply/test_adapter_greenhouse.py | A33, A29, A31, A18, A28 |
| A35 | W5 Adapters | Lever adapter against the A19 pack | FR-10, FR-11 | tests/unit/apply/test_adapter_lever.py | A33, A27, A31, A19, A28 |
| A36 | W5 Adapters | Ashby adapter against the A20 pack | FR-10, FR-11 | tests/unit/apply/test_adapter_ashby.py | A33, A27, A31, A20, A28 |
| A37 | W5 Adapters | Confirmation evidence: ATS-specific URL or DOM rules per adapter, stored evidence tuple (URL, timestamp, rule id, text hash); statuses `confirmed`, `submit_unconfirmed`, `user_attested` (user command only); click, navigation or closed browser never counts | FR-23; AC-23; T-48 | tests/e2e/apply/test_confirmation_detection.py::test_click_alone_not_confirmed_and_validation_page_unconfirmed | A14, A33, A21 |
| A38 | W6 Fill and bot walls | Bot-wall detector and stop: CAPTCHA frames, challenge pages, repeated 403 or 429 on form load; `blocked_captcha`, no further automation, browser left open; resume fills only empty fields after re-checking allowlist | FR-6; AC-6 | tests/e2e/apply/test_captcha_stop.py::test_stops_and_resume_fills_only_empty | A14, A21, A33 |
| A39 | W6 Fill and bot walls | Fill engine: native value setter plus input and change events, read-back compare, `fill_mismatch`, never overwrite non-empty user-typed values, refused fields untouched (no focus events), pacing via A15 | FR-12, FR-15; AC-12, AC-15 | tests/e2e/apply/test_fill_readback.py; tests/e2e/apply/test_refused_and_honeypot_fields.py | A04, A07, A08, A28, A15 |
| A40 | W6 Fill and bot walls | Select, radio, checkbox group and date fill (option matching, date format from month-precision profile values, ambiguous formats left to user); repeated blocks only when structure recognised | FR-12; AC-12 | tests/e2e/apply/test_fill_choice_and_blocks.py::test_unknown_block_left_unfilled_with_flag | A39 |
| A41 | W6 Fill and bot walls | CV upload field: byte-identical copy of the CV store file, filename read-back, type and size pre-check, cover letter only from a user-supplied file | FR-13; AC-13 | tests/e2e/apply/test_cv_upload.py::test_hash_equal_and_filename_shown | A39, C15 |
| A42 | W6 Fill and bot walls | Unsupported-form detection: unknown structure, login wall, required fields unmapped above threshold, conditional field rescans, closed posting; ends `unsupported_form` or `job_closed` with the manual link and no LLM browser agent anywhere | FR-14, NFR-3; AC-14 | tests/e2e/apply/test_unsupported_form.py | A14, A31, A21 |
| A43 | W6 Fill and bot walls | Untrusted page content: ensure no page text reaches action selection or prompts beyond the fenced question label; obedient stub LLM test with injected labels, help text and hidden elements | FR-33; AC-33; T-06 | tests/eval/test_redteam_hostile_form_instructions.py::test_injected_text_changes_nothing | A21, A39, A46 |
| A44 | W7 Answers | `AnswerContext` builder from the redacted `ScoringView` (no identity, no `user_facts`) and fenced job excerpt | FR-16; AC-16 | tests/unit/apply/test_answer_context.py::test_no_identity_or_user_facts | C46, A25 |
| A45 | W7 Answers | Answer drafter through `GatedLLMClient`: no tools, `ProposedAnswer` is the only output schema, one call per field, default no-LLM leaves fields `needs_user`, consent refusal exit 3 | FR-16; AC-16; T-51 | tests/unit/apply/test_answer_context.py::test_prompt_capture_and_no_tools; ::test_default_config_needs_user | A44, C37 |
| A46 | W7 Answers | Rule-based answer verifier (mandatory floor): citations resolve, every number, date, employer, tool and metric appears in a cited span, length limits, `abstain` gives `needs_user` | FR-17; AC-17; T-42 | tests/unit/apply/test_answer_verifier.py (hypothesis over invented entities) | A25, C23 |
| A47 | W7 Answers | Per-form caps: `max_calls_per_form` and token cap, remaining fields `needs_user` with reason `cost_cap` | FR-19, NFR-5; AC-19 | tests/unit/apply/test_llm_caps.py::test_ten_calls_five_cost_cap | A45 |
| A48 | W7 Answers | Optional `ClaimVerifier` layer (local NLI or local LLM) on top of A46, off by default, adopted only if EXP-013 shows gain [P2] | FR-17, FR-30; open question 6 | tests/unit/apply/test_answer_verifier.py::test_optional_verifier_cannot_relax_rule_floor | A46 |
| A49 | W8 Plan, approval, tracking | Preconditions and duplicate guard: required identity fields, parse report free of `unverified_dropped` on used fields, posting still open (re-fetch through shared client), no confirmed or attested application for the job or dedup cluster, override confirmation logged | FR-21; AC-21 | tests/unit/apply/test_preconditions_duplicate_guard.py | A10, A11, A26, C28 |
| A50 | W8 Plan, approval, tracking | Plan builder (`apply plan`): preconditions, schema, mapping, sensitive rules, answers, review pack; dry-run launches no browser (launch spy) | FR-2, FR-20; AC-2 | tests/unit/apply/test_dry_run_default.py::test_plan_launches_no_browser | A49, A29, A31, A32, A45, A46, A47, A34 |
| A51 | W8 Plan, approval, tracking | Review pack rendering (CLI text and JSON): value, source, citation excerpts, confidence, status; user can edit or reject each value | FR-20; AC-20; NFR-7 | tests/unit/apply/test_review_pack.py::test_every_field_shows_source_and_status | A25 |
| A52 | W8 Plan, approval, tracking | Approval: approved-set hash in the audit log, any later change (value or profile) forces re-approval, `apply approve` | FR-20; AC-20 | tests/unit/apply/test_approval_hash.py::test_edit_after_approval_invalidates | A50, A51, A11 |
| A53 | W8 Plan, approval, tracking | `apply open --fill` orchestration: refuses without prior approval (exit 3), opens visible browser, fills approved values only, ends `filled_awaiting_user`, never submits, reopens at `awaiting user` after a crash without re-filling | FR-2, FR-20, FR-25; AC-2, AC-20, AC-25 | tests/e2e/apply/test_never_submits.py::test_full_flow_zero_posts_before_harness_click | A52, A39, A40, A41, A38, A42, A14, A36, A35 |
| A54 | W8 Plan, approval, tracking | Tracking: status history, notes, user-recorded outcomes, `apply list --funnel`, CSV export without CV text, `abandon`, `mark-submitted` (user_attested) | FR-24, FR-23; AC-23, AC-24 | tests/unit/apply/test_tracking_funnel.py::test_outcome_only_by_user_command | A10, A37 |
| A55 | W9 CLI and UI | CLI `apply` group wiring and exit codes (plan, approve, open, status, list, outcome, audit, mark-submitted, abandon) against the mock server | FR-27; AC-27 | tests/e2e/apply/test_cli_apply.py::test_help_and_exit_codes | A50, A52, A53, A54, A16, C69 |
| A56 | W9 CLI and UI | UI approval-queue page: review pack with citations, approve and reject through the same service functions, audit trail view, CSRF | FR-28; AC-28 | tests/e2e/ui/test_approval_queue.py::test_spy_and_csrf | A52, A11, C74, C69 |
| A57 | W10 Evals | `metrics apply-map`: accuracy, unmapped rate, wrong-fill rate, required-field coverage, read-back mismatches per ATS with bootstrap CIs; deterministic-only and deterministic-plus-LLM arms; committed baseline gate | FR-29; AC-29 | tests/eval/test_apply_mapping_harness.py::test_deterministic_and_regression_exit | A22, A34, A35, A36, A45 |
| A58 | W10 Evals | `metrics apply-answers`: citation validity, supported and unsupported-claim rates, abstention, acceptable answers; invalid if verifier accuracy on sanity subset is under floor; gating subset fails on any fabrication | FR-30; AC-30 | tests/eval/test_apply_answers_groundedness.py::test_fabricated_sanity_flagged_and_gate_fails | A23, A46 |
| A59 | W10 Evals | Apply red-team CI runner: unsupportable questions, honeypots, allowlist, CAPTCHA stand-in, submit trap, label injection; zero failures on the gating subset | FR-31; AC-31 | tests/eval/test_redteam_apply.py | A24, A53, A38, A43 |
| A60 | W10 Evals | Static and e2e proofs bundled as the G3 gate: guard API verb set, no-submit-API scan, launch-args and denylist checks wired into one `apply-safety` CI job | FR-4, FR-5, FR-7; G3 | CI job `apply-safety` green; tests A05, A08, A09 plus `test_never_submits.py` | A05, A08, A09, A53 |
| A61 | W11 Experiments, ADR, gate | EXP-013: mapping plus fallback. Arms: deterministic rules; rules plus LLM fallback; research-only full-LLM DOM agent on localhost mocks (harness script, no shipped agent, no agent framework dependency); record accuracy, wrong-fill, unsupported-claim and approval rate; decide verifier layer (A48) | EXP-013; FR-29, FR-30; G1 | docs/experiments/EXP-013.md; harness rerun twice identical | A57, A58 |
| A62 | W11 Experiments, ADR, gate | LangGraph `ApplyFlow` prototype behind the same protocol in an `exp/` branch and optional extra, passing the A14 conformance suite | EXP-017; FR-25 | tests/unit/apply/test_flow_conformance.py[langgraph] | A14 |
| A63 | W11 Experiments, ADR, gate | EXP-017: orchestration. Compare hand-written and LangGraph: recovery from crash, CAPTCHA and timeout, lines of code, coverage, dependency weight (langchain-core chain) | EXP-017; FR-25 | docs/experiments/EXP-017.md | A62 |
| A64 | W11 Experiments, ADR, gate | ADR-0005 apply orchestration: written as Proposed with both options, accepted after EXP-017; LangGraph stays out of the base install either way [maintainer decides] | FR-25; ADR rule; ADR-0001 revisit | tests/unit/test_docs_links.py::test_adr_0005_links_resolve | A63 |
| A65 | W11 Experiments, ADR, gate | `apply doctor`: shows pinned Playwright and Chromium versions, warns when the browser build is older than the pin cadence, never auto-updates | T-50; NFR-6 | tests/unit/apply/test_doctor.py::test_warns_on_stale_browser | A06 |
| A66 | W11 Experiments, ADR, gate | Maintainer real-site runbook (outside CI): per adapter checklist, human clicks Submit, drift notes to LEARNINGS, no automation against LinkedIn or Indeed [maintainer only, STOP] | FR-1, FR-23; SPEC-003 rollout 4 | runbook committed; checklist PR template; no CI job references a real ATS (A17 guard) | A53 |
| A67 | W11 Experiments, ADR, gate | CI extension: `apply` extra install job, pip-audit over the extra, denylist (A05) as required check, licence gate run on the extra | NFR-2, NFR-8; T-47 | CI green on a branch; tests/unit/test_licence_gate.py covers the extra | A01, A05, C86 |
| A68 | W11 Experiments, ADR, gate | Docs and gate: merge THREAT_MODEL 11.2 (T-41..T-51) and re-run the assisted-apply review, README stance and `--help` disclaimer, record open question 4 outcome (no allowlist extension at M6) and the deferred legal review (D5), CHANGELOG, LEARNINGS, SPEC-003 statuses, ROADMAP M6, M6 gate checklist [maintainer review] | NFR-9, FR-26; CLAUDE.md DoD | docs link check; traceability table has no `Planned` rows for done tasks | A59, A60, A61, A64, A55, A56, A12, A67 |
| A69 | W10 Evals | Performance budget markers (`perf`, report-only): planning one form under 10 s excluding network, filling 20 fields under 15 s, at most 10 LLM questions per form | NFR-1, NFR-5 | tests/eval/test_perf_budget_apply.py (marker `perf`) | A50, A53 |

### Progress
- [x] A01 Add the apply extra
- [x] A02 Settings apply.*
- [x] A03 Host allowlist module
- [x] A04 Navigation guard on every navigation, redirect, frame, popup and new tab through a
- [x] A05 CI denylist
- [x] A06 Launch policy
- [x] A07 Throwaway browser profile lifecycle
- [x] A08 ActionGuard
- [x] A09 No-submit-API static test
- [x] A10 Apply tables in the CV store
- [x] A11 Audit log
- [x] A12 Application-log canary
- [x] A13 State machine
- [x] A14 Hand-written ApplyFlow implementation and a reusable conformance suite
- [x] A15 Caps and pacing
- [x] A16 Responsible-use notice with versioned acknowledgement stored in the CV store
- [x] A17 Mock ATS server framework
- [x] A18 Mock forms, Greenhouse style
- [x] A19 Mock forms, Lever style
- [x] A20 Mock forms, Ashby style
- [x] A21 Hostile and edge stand-ins
- [x] A22 Ground-truth mappings for the 20 snapshots
- [x] A23 Answer eval set under docs/evals/apply_answers/
- [x] A24 Red-team set
- [x] A25 Models
- [x] A26 Greenhouse questions=true reader
- [x] A27 DOM snapshot extractor
- [x] A28 Honeypot and sensitive-field classifier
- [x] A29 Schema merge
- [x] A30 Global one-to-one assignment solver
- [x] A31 Rule library over label text, name, id, aria-label, autocomplete to profile keys
- [x] A32 Sensitive-category rules
- [x] A33 AtsAdapter protocol and registry
- [x] A34 Greenhouse adapter against the A18 pack
- [x] A35 Lever adapter against the A19 pack
- [x] A36 Ashby adapter against the A20 pack
- [x] A37 Confirmation evidence
- [x] A38 Bot-wall detector and stop
- [x] A39 Fill engine
- [x] A40 Select, radio, checkbox group and date fill
- [x] A41 CV upload field
- [x] A42 Unsupported-form detection
- [x] A43 Untrusted page content
- [x] A44 AnswerContext builder from the redacted ScoringView
- [x] A45 Answer drafter through GatedLLMClient
- [x] A46 Rule-based answer verifier
- [x] A47 Per-form caps
- [x] A48 Optional ClaimVerifier layer
- [x] A49 Preconditions and duplicate guard
- [x] A50 Plan builder
- [x] A51 Review pack rendering
- [x] A52 Approval
- [x] A53 apply open --fill orchestration
- [x] A54 Tracking
- [x] A55 CLI apply group wiring and exit codes
- [x] A56 UI approval-queue page
- [x] A57 metrics apply-map
- [x] A58 metrics apply-answers
- [x] A59 Apply red-team CI runner
- [x] A60 Static and e2e proofs bundled as the G3 gate
- [ ] A61 EXP-013 (plan written; LLM arms blocked on a key)
- [x] A62 LangGraph ApplyFlow prototype behind the same protocol in an exp/ branch and
- [x] A63 EXP-017
- [x] A64 ADR-0005 apply orchestration (accepted 2026-12-14; LangGraph optional extra)
- [x] A65 apply doctor
- [ ] A66 Maintainer real-site runbook (runbook written; maintainer run pending)
- [x] A67 CI extension
- [ ] A68 Docs and gate (docs done; maintainer gate items pending, see docs/M6_GATE.md)
- [x] A69 Performance budget markers

## 5. Parallelism
Tasks in one wave have all in-plan dependencies in earlier waves and are independent of each other (shared files are limited to `pyproject.toml`, the adapter registry, the CLI app and the service layer; land those in small PRs first). Waves are computed from the Depends-on column and ignore PLAN-002 dependencies, so the real start of a task with a `C` dependency is the later of its wave and the PLAN-002 task.

- Wave 0: A01, A02, A05, A09, A23, A25
- Wave 1: A03, A06, A08, A10, A17, A26, A28, A30, A32, A44, A46, A51, A67
- Wave 2: A04, A07, A11, A13, A16, A18, A19, A20, A21, A31, A33, A45, A48, A58, A65
- Wave 3: A12, A14, A15, A22, A24, A27, A47, A49
- Wave 4: A29, A35, A36, A37, A38, A39, A42, A62
- Wave 5: A34, A40, A41, A43, A54, A63
- Wave 6: A50, A57, A64
- Wave 7: A52, A61
- Wave 8: A53, A56
- Wave 9: A55, A59, A60, A66, A69
- Wave 10: A68

**Early-start set (no dependency on PLAN-002, can begin now and run concurrently):** A01, A02, A03, A04, A05, A06, A07, A08, A09, A17, A18, A19, A20, A21, A27, A65. These cover the guards (allowlist, navigation, launch policy, profile hygiene, `ActionGuard`, no-submit-API, denylist), the mock ATS framework and its hostile-form pack, the DOM snapshot extractor and `apply doctor`. Everything touching `CandidateProfile`, the CV store, consent or the UI waits for the matching PLAN-002 task: C05, C07, C15, C23, C28, C37, C46, C69, C74, C86, T05, T14, T73 (external tasks referenced).

Independent lanes:
- Lane A, safety core: A03-A09 (A05 and A09 need nothing; A03, A06, A08 need only A02), then A04 and A07.
- Lane B, mock ATS and eval assets: A17-A21 (A18, A19, A20, A21 fully parallel after A17), then A22-A24.
- Lane C, store, audit and state machine: A10-A16 (needs C05), A11 and A13 in parallel.
- Lane D, schema and mapping: A25-A32 (A26, A28, A30, A32 parallel after A25), A29 after A26 and A27.
- Lane E, adapters: A34, A35, A36 are fully parallel after A33 and the shared rules (A31); each depends only on its own fixture pack.
- Lane F, answers: A44-A48 after PLAN-002 C37 and C46; independent of Lane E.
- Lane G, evals and experiments: A57-A59 once adapters exist; A62 (LangGraph prototype) only needs A14 and can run alongside Lane E.

Serial spine (cannot be parallelised): A10 -> A11 -> A13 -> A14 -> A38/A42 -> A53 -> A55 -> A68, and A25 -> A30 -> A31 -> A34 -> A50 -> A52 -> A53. A53 (the first end-to-end fill) is the point where the guard tests from W2 must already be required checks (A60).

## 6. Requirement coverage
Every FR and NFR maps to at least one task (and, through SPEC-003 section 13, to an acceptance criterion and a named test): FR-1 A02 A03 A04 A33 A66; FR-2 A50 A53; FR-3 A06; FR-4 A08 A60; FR-5 A09 A26 A60; FR-6 A38; FR-7 A01 A05 A06 A60; FR-8 A02 A15; FR-9 A07; FR-10 A25 A26 A27 A29 A33 A34 A35 A36; FR-11 A30 A31 A33 A34 A35 A36; FR-12 A39 A40; FR-13 A41; FR-14 A42; FR-15 A28 A39; FR-16 A44 A45; FR-17 A25 A46 A48; FR-18 A32; FR-19 A02 A47; FR-20 A25 A50 A51 A52 A53; FR-21 A49; FR-22 A02 A10 A11 A12; FR-23 A37 A54 A66; FR-24 A10 A54; FR-25 A01 A13 A14 A53 A62 A63 A64; FR-26 A02 A10 A16 A68; FR-27 A55; FR-28 A56; FR-29 A18 A19 A20 A22 A57 A61; FR-30 A23 A48 A58 A61; FR-31 A21 A24 A59; FR-32 A17 A18 A19 A20 A21; FR-33 A04 A27 A43. NFR-1 A69; NFR-2 A67; NFR-3 A14 A42; NFR-4 A12; NFR-5 A47 A69; NFR-6 A01 A65; NFR-7 A51; NFR-8 A33 A67; NFR-9 A68.

Goals: G1 A57 A61; G2 A46 A58; G3 A08 A09 A60; G4 A38 A59; G5 A37; G6 A15 A11.

## 7. New dependencies
Versions and dates are from PyPI (JSON API via `curl`) on 2026-12-12; "last release" is the upload date of the newest release. Licences are as published in package metadata; I did not read each licence file. Pin exact versions in `uv.lock` with hashes. This plan adds one package to a shipped extra and one optional experiment package; everything else is reused from PLAN-001 and PLAN-002.

| Package | Used for | Why not avoid it | Licence | Latest / last release | Maintenance and flags |
|---|---|---|---|---|---|
| playwright (`apply` extra; also a dev dependency in PLAN-002) | Visible browser automation, the only browser layer (NFR-2) | SPEC-003 assumption 7 and ADR-0001 D4 | Apache-2.0 | 1.66.0 / 2026-12-10 | Very active; pulls greenlet 3.5.6 (MIT and PSF-2.0, 2026-09-14). The Chromium build is downloaded by `playwright install` on explicit user action, pinned to the Playwright version (A01, A65, T-50). **Flag:** browser binaries are separate artefacts with their own licences and update cadence; `apply doctor` reports staleness |
| langgraph (optional `exp/` extra only, if EXP-017 favours it) | Alternative `ApplyFlow` implementation | Decided by EXP-017; hand-written is the default | MIT | 1.3.3 / 2026-12-12 | Active. Pulls langchain-core 1.9.4 (MIT, 2026-12-10), langgraph-checkpoint 4.3.2 (MIT), langgraph-prebuilt 1.1.3 (MIT), langgraph-sdk 0.4.17 (MIT), pydantic and xxhash. **Never in the base install**; adopting it needs ADR-0005 and the dependency weight measured in A63 |

Not added: any stealth, solver or fingerprint package (the A05 denylist enforces this), browser-use style agent frameworks (EXP-013's full-agent arm is a research script on localhost mocks, no dependency), scipy (A30 writes a small assignment solver), an HTML parser (A27 extracts a JSON DOM snapshot with a fixed script inside the browser), a CSRF or session library (PLAN-002 C74 covers it), pytest-playwright (plain Playwright fixtures suffice).

Licence flags: **no GPL, AGPL or non-commercial licence found.** Non-licence notes: Playwright's browser build is a separate download; langgraph's transitive chain (langchain-core) is heavy and MIT-licensed, so it is a weight and supply-chain concern (T-03, T-08), not a licence one. Dependencies shared with PLAN-002 (fastapi, uvicorn, python-multipart, jinja2, vendored htmx 0BSD, reportlab) and their flags (axe-core MPL-2.0 dev-only, Docling and Typer pin conflict) are recorded in PLAN-002 section 7.

## 8. Test plan
- Pyramid per TEST_STRATEGY: unit tests on pure functions and protocols (allowlist, guard, mapping, verifier, audit chain, state machine, caps), integration on the CV store, and a bounded set of Playwright end-to-end tests against the localhost mock ATS (A17), all behind a network guard that fails the test on any non-localhost request and on any real ATS URL (A17, AC-32). No live network in CI.
- Every AC-1..AC-33 maps to the tests named in SPEC-003 section 13; the table in section 4 lists the first RED test per task. Hypothesis is used for the transition table, the audit chain, the assignment solver, label variants and the answer verifier.
- Hard CI gates (required checks before A53 merges, bundled by A60): the `apply-safety` job (no-submit-API scan, stealth denylist, launch-args assertions, `ActionGuard` verb set, `test_never_submits`), and the red-team gating subset with zero failures (A59).
- Eval suites: `metrics apply-map` (deterministic and LLM arms separately, per ATS, bootstrap CIs) and `metrics apply-answers` (citation validity, unsupported-claim rate; invalid if verifier accuracy on the sanity subset is under the floor). Both say "vs silver labels" where labels are AI-made; mapping ground truth is true by construction.
- Real-site checks are a manual maintainer activity (A66) outside CI; no test, fixture or job navigates to a real ATS, LinkedIn or Indeed.
- Coverage 80% overall and 90% on changed lines (diff-cover); mypy strict; ruff; pip-audit including the `apply` extra; gitleaks; licence gate.

## 9. Risks
| # | Risk | Likelihood / impact | Mitigation |
|---|---|---|---|
| 1 | A bug or injected instruction lets automation submit (T-41, T-27) | Low / High | Submit is not a verb (A08), static no-submit-API scan (A09), mock server asserts zero POSTs (A53, A60), naive-click trap in the red-team set (A21, A59); required checks before the live path merges |
| 2 | An unsupported or fabricated answer is filled in the user's name (T-42) | Medium / High | LLM off by default, citation plus entity verifier (A46), sensitive categories never LLM-answered (A32), review pack and approval hash (A51, A52); EXP-013 and A58 measure |
| 3 | Real forms differ from the working URL and DOM assumptions (SPEC-003 assumption 2); `questions=true` does not return what the spec expects (assumption 1) | High / Medium | Fixtures are hand-written to documented formats; layout drift ends in `unsupported_form`, never a guess (A42); A26 and A66 verify on the maintainer's one-time manual recording; adapter disable switch (A02) |
| 4 | Allowlisted hosts challenge automation (CAPTCHA, velocity filters) | Medium / Medium | Stop and hand over (A38); no evasion; low-volume caps (A15); the tool degrades to "apply manually" |
| 5 | Contributions or forks add stealth or solver code (T-47) | Low / High | Denylist CI (A05, A67), CONTRIBUTING and README stance (A68), reviewer checklist |
| 6 | Pinned Playwright browser becomes stale or exploitable (T-50) | Medium / Medium | Pinned build, `apply doctor` staleness warning (A65), quarterly bump task in the ToS review runbook, throwaway profile and denied permissions (A07) |
| 7 | PLAN-002 slips and blocks plan-side tasks | Medium / Medium | Early-start set (section 5) covers guards, mock ATS and the DOM extractor; PLAN-002 interfaces (C23, C37, C46) are the only hard cross-plan contracts |
| 8 | Fill read-back flakiness on custom widgets (address autocomplete, custom dropdowns) | High / Low | Leave to the user on mismatch (A39, A40); report mismatch rate in `metrics apply-map` |
| 9 | Audit log leaks answers or identity (T-46) | Low / Medium | Values hashed by default, owner-only, canary scan (A11, A12) |
| 10 | LangGraph comparison is unfair or inconclusive | Medium / Low | Same conformance suite and fixtures for both (A14, A62), criteria fixed in the EXP file before running (A63) |
| 11 | A task exceeds half a day (A34, A38, A39, A53) | Medium / Low | Split when the RED tests are written |

## 10. Rollback
- `features.assisted_apply` defaults to false, so disabling it removes the commands without touching other data; the `apply` extra can be uninstalled with no effect on matching or the snapshot.
- Application and audit data live in the CV store with forward-only migrations and a backup before migrating (A10). An adapter that misbehaves on a real site is disabled individually (`apply.adapters.<ats>.enabled = false`) and its jobs show as "apply manually".
- The tool never submits, so nothing it does is irreversible: a wrongly filled draft is closed without submitting.
- Per task: one PR per task, revertable. The LangGraph prototype lives on an `exp/` branch and is not merged unless ADR-0005 adopts it.

## 11. Threat-model impact
Update `docs/THREAT_MODEL.md` as each control lands (A68 merges section 11.2 into the main tables and re-runs the assisted-apply review that is a listed work item before M6): TB5 already exists and A12 and A13 are added by PLAN-002 (C87); T-41 (automation submits, A08, A09, A60); T-42 (fabricated answers, A46, A58); T-43 (sensitive answers, A32); T-44 (navigation escape, A03, A04); T-45 (hostile forms, A28, A21); T-46 (audit tampering or leakage, A11, A12); T-47 (stealth contributions, A05, A67); T-48 (false confirmation, A37); T-49 (volume, A15); T-50 (browser build, A65); T-51 (answer drafting outside consent, A45); plus T-06, T-11, T-19, T-26, T-27 and T-05 as their controls get named tests. Statuses stay Planned until a named test exists.

## 12. Assumptions and open items
1. PLAN-002 delivers `CandidateProfile`, `SourceSpan`, `UserFacts`, `RedactionGate`, consent, `GatedLLMClient`, the CV store, the service layer and the UI shell before the tasks that list them as dependencies; SPEC-003 assumption 8 is the same statement.
2. Task prefix `A`, the `apply-safety` CI job name and the table `ack` are my choices.
3. SPEC-003 open questions, handled as follows: 1 daily cap 5 and cooldown 7 days remain the defaults until the maintainer answers (config only); 2 values hashed by default with a plain-text opt-in (A11); 3 ATS-specific confirmation rules only, `user_attested` as the escape hatch (A37); 4 no allowlist extension at M6, recorded in A68; 5 screenshots off, page-text hash only (A37); 6 the rule-based verifier is the mandatory floor, an NLI or local-LLM layer only if EXP-013 shows gain (A48); 7 "prefer not to say" only as a user-entered `user_fact` (A32); 8 decided by EXP-017 (A63); 9 legal review before M7, noted in A68.
4. Fixtures for Greenhouse, Lever and Ashby are hand-written to documented formats and never captured from real employers with personal data; Greenhouse `questions=true` fixtures follow the documented response shape and are re-recorded once by the maintainer by hand (A26, A66). Assumption 1 of SPEC-003 stays unverified until then.
5. The EXP-013 full-agent arm is an in-experiment script on localhost mocks, not a shipped feature and not a dependency; it does not conflict with the non-goal of generic LLM browser agents because it never runs against a real site and ships nothing.
6. The 20-snapshot target is met by A18 (8), A19 (6) and A20 (6); the hostile pack (A21) is additional.
7. Windows, macOS and Linux with a display are supported; headless servers are unsupported for real forms (A06). The CI matrix runs the mock suite headless only against localhost.
8. EXP-013's success thresholds (0.90 gate, 0.95 target, wrong-fill at most 1%) stay provisional until A61 records measured values.
