# SPEC-006: Apply orchestration (three tiers, supervisor, memory), one-surface apply, and all IT roles
| Field | Value |
|---|---|
| Status | Approved by the maintainer's instruction of 2026-12-20 ("go now"); built in slices, see section 12 |
| Owner | repo maintainer |
| Created / Updated | 2026-12-20 |
| Related | Supersedes parts of [SPEC-003](SPEC-003-assisted-apply.md) (listed in section 3.1); [SPEC-001](SPEC-001-core-engine-and-weekly-snapshot.md) FR-21 (role family); [SPEC-005](SPEC-005-measured-ai-layer-and-agents.md) (agent runtime) |

## 1. Problem
- Applying needs both the terminal and the UI: a plan starts in the terminal, approval happens in the UI, and the browser opens from the terminal again. A user who prefers one surface cannot stay on it.
- Only Greenhouse postings can be planned, and a form the rules cannot map ends the application. Nothing escalates.
- The user must press Submit on every application. The maintainer has decided that the person running the toolkit carries the responsibility for what it submits and may switch on automatic submission for themselves.
- Only AI/ML role families are classified, so software, network, QA, support and other IT postings all fall into `other`.

## 2. Goals and success metrics
- G1: every apply step can be done entirely in the UI or entirely in the CLI; both call the same service functions.
- G2: an application that tier 1 cannot finish is retried by tier 2, then tier 3, with the reason for each hand-over recorded; the share finished without the user is reported per tier.
- G3: a supervisor agent plans, delegates, monitors and reports a run of applications; sub-agents share one whiteboard.
- G4: three memory layers exist behind one interface, and the long-term layer answers similarity queries over stored postings and past applications.
- G5: IT role families beyond AI/ML are classified, with no change to how existing AI/ML postings are classified.

## 3. Non-goals
- Defeating CAPTCHAs, evading bot detection (stealth or anti-detect browsers, fingerprint spoofing, proxy rotation), or getting past a login or access control without the user's own account. Tier 3 signs in with the user's own credentials and hands a challenge to the user (FR-14, FR-15). The challenge hand-over is a single interface (FR-16) so the maintainer can attach their own handler; none ships.
- A hosted service, multi-user accounts, or applying on behalf of other people.
- LinkedIn and Indeed automation (unchanged from SPEC-003).

### 3.1 What this changes in SPEC-003
| SPEC-003 rule | Now |
|---|---|
| The user presses Submit on every application | Default unchanged. `apply.submit_mode: auto` (config file, off by default) lets the orchestrator submit an application whose plan the user approved, or, with `apply.approval_mode: auto`, one that meets the auto-approval rules in FR-9 |
| The notice can only be acknowledged in a terminal | It can also be acknowledged in the UI (FR-2) |
| The UI never opens a browser | The UI may start the fill and show its progress (FR-4) |
| Hosts limited to Greenhouse, Lever and Ashby | Tier 3 may open any host the user adds to `apply.allowlist.extra_hosts`; LinkedIn and Indeed stay refused |
| Tests that prove no submit ever happens | They stay and run in the default mode; new tests cover `submit_mode: auto`. This is a spec change, so those tests are amended, not weakened |

## 4. Users and stories
- As a job seeker who prefers the UI, I want to plan, approve, fill and track an application without opening a terminal.
- As a job seeker who prefers the terminal, I want the same, without opening the UI.
- As a job seeker, I want an application that a script could not finish to be retried by something more capable, and to be told when it needs me.
- As a job seeker outside AI/ML, I want software, network, QA and support roles found and matched.

## 5. Functional requirements
| ID | Requirement | Priority |
|---|---|---|
| FR-1 | Every apply operation MUST exist as one service function, called by both a CLI command and a UI route: plan, review, edit, approve, reject, open and fill, status, mark submitted, abandon, outcome, audit. | P0 |
| FR-2 | The UI MUST show the responsible-use notice and record its acknowledgement through a CSRF-protected form. The notice text MUST state who is responsible for submissions. | P0 |
| FR-3 | The matches page and the job page MUST offer "Plan application" for each job; a job that cannot be planned shows the reason and the link. | P0 |
| FR-4 | The UI MUST be able to start the fill for an approved application and show its state until it ends. | P0 |
| FR-5 | The application page in the UI MUST offer mark submitted, abandon and outcome. | P1 |
| FR-6 | Tier 1 (scripts) MUST be the existing deterministic flow and MUST report every result as a structured event: outcome, failure code, evidence. | P0 |
| FR-7 | Tier 2 (LLM-assisted) MUST map fields and choose values the rules could not, from the user's profile only, with schema-validated output, and MUST report the same event shape. | P0 |
| FR-8 | Tier 3 (browser agent) MUST drive a visible browser step by step under step, time, token and cost caps, and MUST report the same event shape. | P1 |
| FR-9 | An analyser MUST read each tier's events and decide: done, retry the same tier, escalate, or send to the user. Its rules MUST be deterministic first; an LLM MAY be consulted for an unclassified failure. With `approval_mode: auto` it MAY approve a plan only when every required field has a value from the profile and no field is sensitive or unverified. | P0 |
| FR-10 | A supervisor MUST accept a goal (jobs to apply to), produce a task list, delegate each task to a tier through the analyser, enforce the run budget, and write a final report: per job, the outcome, the tier that finished it and what the user must do. | P0 |
| FR-11 | Sub-agents MUST communicate only through the whiteboard: an append-only, ordered log of typed entries per run, readable by every agent in the run. | P0 |
| FR-12 | Memory MUST have three layers behind one interface: short-term (one run: the whiteboard and task state), medium-term (across runs for a bounded time: per-site form knowledge, recent failures, sessions), long-term (durable: postings, applications and outcomes with embeddings, queried by similarity). | P0 |
| FR-13 | The short- and medium-term layers MUST work with no extra service (SQLite) and MAY use Redis when `ODYSSEAN_MEMORY_REDIS_URL` is set. | P1 |
| FR-14 | Tier 3 MAY sign in to a site only with credentials the user stored for that site; credentials are kept in the OS keyring, never in the database, logs, whiteboard or prompts. | P1 |
| FR-15 | On a CAPTCHA or other human challenge every tier MUST pause that application, tell the user, and resume the same application after the user solves it. | P0 |
| FR-16 | Challenge handling MUST sit behind one `ChallengeHandler` protocol whose only shipped implementation is the hand-over in FR-15. | P1 |
| FR-17 | Sensitive questions (right to work, sponsorship, criminal record, disability, demographics, salary) MUST be answered only from facts the user recorded; a model never chooses them. | P0 |
| FR-18 | Daily cap, per-employer cooldown and pacing MUST stay enforced in every mode; their values stay in the config file. | P0 |
| FR-19 | Every tier action, analyser decision and submission MUST be written to the existing hash-chained audit log. | P0 |
| FR-20 | The role-family classifier MUST add IT families: software engineer, frontend engineer, backend/full-stack engineer, mobile engineer, DevOps/SRE/platform, cloud/infrastructure, network engineer, security engineer, QA/test engineer, IT support/technician, systems administrator, database administrator, solutions/enterprise architect, product/project/delivery manager (technical), UX/UI designer. | P0 |
| FR-21 | A title the existing rules classify MUST keep its family: AI/ML rules run first, unchanged. | P0 |
| FR-22 | Discovery queries, the role filter and the snapshot wording MUST use the widened scope ("UK IT and AI/ML"), with AI/ML figures still reported separately. | P1 |

## 6. Acceptance criteria
- AC-1 (FR-1, FR-3): Given a stored Greenhouse job and a CV, When the user presses "Plan application" on the matches page, Then the same `plan_job` service runs as for `odyssean apply plan` (spy) and the browser lands on the review page.
- AC-2 (FR-2): Given no acknowledgement, When any apply page is opened, Then the notice page is shown; posting the form without a CSRF token is rejected; posting it with one records the acknowledgement and the CLI no longer asks.
- AC-3 (FR-4): Given an approved application, When "Open and fill" is posted, Then `open_application` is called once (spy) and the page shows the resulting state.
- AC-4 (FR-5): mark submitted, abandon and outcome posted from the UI call the same service functions as the CLI.
- AC-5 (FR-6, FR-9): Given tier 1 ends in `unsupported_form`, Then the analyser escalates to tier 2 and the whiteboard holds the event and the decision in order.
- AC-6 (FR-9): Given tier 1 ends in `blocked_captcha`, Then the analyser does not escalate; the application waits for the user.
- AC-7 (FR-10): Given three jobs and a budget that covers two, Then the report lists two attempts and one "not attempted: budget".
- AC-8 (FR-11): Two agents in one run read the same entries in the same order; an entry cannot be changed after it is written.
- AC-9 (FR-12): The same memory test suite passes for the SQLite and the Redis back ends (Redis tests skip without a URL).
- AC-10 (FR-12): Given stored postings with embeddings, a similarity query returns the nearest ones; with no embedder it falls back to keyword search and says so.
- AC-11 (FR-14): No credential value appears in the database, logs, whiteboard or any recorded prompt (static and runtime test).
- AC-12 (FR-15): Given a challenge during fill, the state becomes `blocked_captcha`, no retry is made, and resuming after the user acts continues the same application.
- AC-13 (FR-17): With every mode on auto, a sensitive field with no recorded fact is left for the user and the application is not submitted.
- AC-14 (FR-18): With `submit_mode: auto`, the sixth application in a day is refused by the cap.
- AC-15 (FR-20, FR-21): Each new family has positive and negative title cases; the existing role-family tests pass unchanged; on the frozen human-labelled postings the predictions for AI/ML families are identical before and after.
- AC-16 (default mode): with `submit_mode` unset, no tier clicks Submit (the existing never-submits proofs pass unchanged).

## 7. Non-functional requirements
| ID | Category | Requirement |
|---|---|---|
| NFR-1 | Security / privacy | No CV text reaches a cloud model except through the existing consent and redaction gate. Page content is untrusted: it is fenced in prompts and can never add a tool or a host. |
| NFR-2 | Cost | Each run has a call, token and cost cap; a tier that reaches its cap reports `budget` and stops. |
| NFR-3 | Reliability | A crash loses no decision: the whiteboard and task state are durable, and a run can be resumed. |
| NFR-4 | Observability | One trace per run with a span per task and tier; counts of finishes, escalations and hand-overs per tier. |
| NFR-5 | Dependencies | Redis client is an optional extra. No stealth, anti-detect or CAPTCHA-solving package is added; the existing denylist checks stay. |

## 8. Interfaces and data
- Config file `apply`: `submit_mode: manual|auto` (default `manual`), `approval_mode: manual|auto` (default `manual`), `tiers: [scripts, llm, browser]`, `allowlist.extra_hosts: []`.
- CLI: `odyssean apply run JOB_ID... [--max-tier N]` (supervisor), `apply ack`, existing commands unchanged.
- UI: `/apply/notice`, `POST /apply/plan`, `POST /apply/approvals/{id}/open`, `/mark-submitted`, `/abandon`, `/outcome`; `/apply/runs/{run_id}` (whiteboard and report).
- Packages: `odyssean.orchestrator` (supervisor, analyser, tiers, whiteboard), `odyssean.memory` (protocol, SQLite and Redis back ends, long-term index).
- Store: apply-store migration adding `orch_run`, `orch_task`, `whiteboard_entry`, `memory_item`.

## 9. Edge cases and failure modes
- A job with no apply link, a closed posting, a duplicate application: reported, not escalated.
- The user closes the browser mid-fill: the task ends `abandoned_by_user`; nothing is retried.
- A model returns output that fails the schema: one bounded retry, then the tier reports `invalid_output` and the analyser escalates or hands over.
- Redis configured but unreachable: fall back to SQLite and report degraded.

## 10. Assumptions
- A1: "the user carries the liability" means automatic submission is a choice each person switches on for their own applications; it stays off by default.
- A2: "long-term memory holding all scraped data as embeddings" reuses the existing embedder and the jobs database; a separate vector database is not added until an experiment shows the exact search is too slow.
- A3: the stop gates in CLAUDE.md are waived for this spec by the maintainer's "go now"; the spec, plan, tests-first and verification steps are still followed.
- A4: the snapshot brand keeps the AI/ML headline figures; the widened families add a section and do not change the historical series.

- A5: the maintainer asked for all IT roles, so `ODYSSEAN_ROLE_SCOPE` defaults to `it`. This departs from section 12 (new keys default to today's behaviour) for that one key.
- A6: the maintainer approved the `keyring` dependency on 2026-12-20 for FR-14.
- A7: "supervisor" and "analyser" are built as deterministic rules, not model-driven agents; only tier 2 calls a model (ADR-0015). A model-driven supervisor would need an experiment showing it decides better than the rules.

## 11. Open questions
1. Which sites, beyond Greenhouse, Lever and Ashby, should tier 3 be allowed to open first?
2. Should `approval_mode: auto` exist at all for a first release, or only `submit_mode: auto` after a human approval?
3. Does CLAUDE.md's "Never ... submit a job application without human approval" get reworded to match section 3.1? It is the maintainer's file; this spec does not edit it.

## 12. Rollout and rollback
Slices, each merged behind the existing `features.assisted_apply` flag and the new config keys (all default to today's behaviour):
1. One-surface apply (FR-1 to FR-5).
2. IT role families (FR-20 to FR-22).
3. Whiteboard, memory layers, analyser and supervisor over tier 1 (FR-6, FR-9 to FR-13, FR-19).
4. Tier 2 (FR-7), then tier 3 with credentials and challenge hand-over (FR-8, FR-14 to FR-16).
5. `submit_mode` and `approval_mode` (section 3.1), last, after the tiers are measured.

Rollback: set `apply.tiers: [scripts]` and both modes to `manual`; the new tables are additive.

## 13. Traceability
| Requirement | Acceptance criteria | Tests | Status |
|---|---|---|---|
| FR-1 to FR-5 | AC-1 to AC-4 | tests/e2e/ui/test_approval_queue.py (notice, plan, edit-field, open, mark-submitted and outcome tests); tests/unit/ui/test_cli_parity.py | Built (slice 1). Not yet tried against a real ATS form from the UI |
| FR-6, FR-9 to FR-12, FR-19 | AC-5 to AC-8, AC-10 | tests/unit/orchestrator/test_supervisor.py, test_analyser.py; tests/unit/memory/test_memory_layers.py; tests/unit/apply/test_apply_run_service.py; tests/e2e/apply/test_cli_apply_run.py; tests/e2e/ui/test_apply_runs.py | Built. The supervisor and analyser are deterministic rules, not model-driven |
| FR-13 (Redis; similarity search over stored postings) | AC-9 | `tests/unit/memory/test_recall.py`, `tests/unit/match/test_embedding_cache_on_disk.py` | Partly built. Similarity search over stored postings (`odyssean match similar`) with posting vectors kept on disk. Redis is not built: memory is SQLite only |
| FR-7 | AC-11 | tests/unit/orchestrator/test_tier_llm.py | Built; tested with a fake model only, no eval set for mapping quality yet |
| FR-8, FR-15, FR-16 | AC-12 | tests/unit/orchestrator/test_tier_browser.py, test_challenge.py | Partly built; tested with stand-in pages only. A challenge at planning time ends the task for the user; resuming the same application is not built. Covers Lever and Ashby only |
| FR-14 | | tests/unit/apply/test_credentials.py, test_credential_keyring.py | Built, with one limit: the sign-in is typed and the user presses the button. Stored in the OS keyring (`apply signin`); tested with a stand-in keyring, not the real OS store |
| FR-17, FR-18 | AC-13, AC-14, AC-16 | tests/unit/apply/test_auto_modes.py, test_auto_submit.py; tests/e2e/apply/test_auto_submit_e2e.py | Built; tested against the local mock forms only |
| FR-20, FR-21 | AC-15 | tests/unit/enrich/test_role_family.py | Built (slice 2) |
| FR-22 | AC-15 | tests/unit/test_role_scope.py; tests/unit/connectors/test_search_queries.py; tests/unit/snapshot/test_role_scope_wording.py; tests/unit/ui/test_matches_role_filter.py | Built. The pipeline default is `it` at the owner's request, which departs from section 12 (new keys default to today's behaviour); the snapshot default stays `ai_ml` |
