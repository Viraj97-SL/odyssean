# M6 gate checklist: assisted apply

Status: docs done 2026-12-13; maintainer items pending. PLAN-003 task A68 stays unticked until every pending item below is closed.
Gate definition: ROADMAP M6 ("red-team + eval pass") and SPEC-003 section 12 step 5.

Legend: [x] done and evidenced in the repository; [ ] pending (a maintainer action or a blocker outside the code).

## Automated and documented (done)

- [x] Red-team gating subset has zero failures: `tests/eval/test_redteam_apply.py` (A59; 30 cases in `docs/evals/redteam/apply/`, 21 gating).
- [x] No-submit proofs bundled as the G3 gate (A60): static (`test_action_guard.py`, `test_no_submit_api.py`, launch arguments, stealth denylist) and e2e (`test_never_submits.py`, red-team gating set). They pass locally together; the CI job has not run on GitHub.
- [x] Mapping eval has a committed baseline (`docs/evals/apply_map/baseline.json`) and `metrics apply-map` exits 1 below it (A57). Rules arm: accuracy 0.777, wrong-fill 0.0 (EXP-013).
- [x] Answer groundedness harness runs and fails on any fabricated gating answer (A58). The verifier is the rule floor; no model is wired, so the proposer arm is `not_run`.
- [x] THREAT_MODEL: T-41 to T-51 merged into section 5.6 with mitigations and residual risks; T-06, T-11, T-19, T-26, T-27, LLM06 and 7.1 updated.
- [x] README states the stance (the tool never submits, off by default, allowlisted ATS hosts only) and lists the `apply` commands.
- [x] `odyssean --help` ends with a disclaimer and `odyssean apply --help` states that the user clicks Submit (`tests/unit/test_cli.py`).
- [x] Responsible-use notice with a versioned acknowledgement, and `features.assisted_apply` off by default (A16; `tests/unit/apply/test_ack_and_feature_flag.py`).
- [x] CHANGELOG, LEARNINGS, SPEC-003 statuses and traceability table, ROADMAP M6 updated.
- [x] Docs link tests pass (`tests/unit/test_docs_links.py`).
- [x] Open question 4 outcome recorded: no allowlist extension at M6 (THREAT_MODEL section 10, SPEC-003 section 14).

## Pending: maintainer decisions and actions

- [x] A64: ADR-0005 (apply orchestration) accepted 2026-12-14 as written. The hand-written flow is the default; LangGraph is kept as the optional `apply-langgraph` extra, not the default.
- [ ] A66: run the real-site check by hand following `docs/runbooks/apply-real-site.md`: one real Greenhouse posting and, where possible, Lever and Ashby, a human clicking Submit. Record the outcome in the runbook's checklist (no real content in the repository). This verifies SPEC-003 assumptions 1 and 2 (the `questions=true` shape, URL shapes, DOM structure, confirmation pages) and replaces the mock-derived confirmation rules and CAPTCHA indicators where they differ. Until then every "Done" in THREAT_MODEL for T-41 to T-51 means "on mocks".
  - Partial evidence, 2026-12-20: `odyssean apply run` on 8 real Greenhouse-hosted postings read the live `questions=true` schema and planned 4 through to "awaiting approval"; the other 4 stopped because the profile had no phone number. This confirms the schema shape and the URL shape for Greenhouse only. No form was opened in a browser and nothing was submitted, so the DOM structure, confirmation pages and CAPTCHA indicators are still unverified, and Lever and Ashby (no public schema) are untested on real pages.
- [ ] A61: run EXP-013 arms 2 and 3 (rules plus LLM fallback, research-only full-LLM agent on the localhost mocks). Needs a working Gemini API key; none is configured. The result decides whether the optional claim verifier (A48) is built. A58 and A23 also need the silver labelling run (two labellers, an adjudicator, kappa at least 0.6) before the answer set can be frozen.
- [ ] Make `apply-safety` a required status check in branch protection (the old job name no longer exists), after confirming the workflow runs green on GitHub once. CI for A60 and A67 has not been seen to run.
- [ ] D5, deferred legal review: still due before M7 (v1.0); it is not an M6 blocker. Decide who commissions it and whether it can change the allowlist or the pre-fill-on-approval design (SPEC-003 open question 9).
- [ ] Open question 4: no allowlist extension at M6 is the recorded outcome; the maintainer confirms it by closing this gate.
- [ ] Open questions 1 and 2 (daily cap and cooldown defaults, hashed against plain-text audit values) keep their defaults until the maintainer answers.
- [ ] Review and sign off the assisted-apply threat review (THREAT_MODEL section 9 work item) and this checklist, then tick A68 in PLAN-003.

## Known limits to accept at sign-off

- Redirect hops are detected after they are sent, not prevented (T-44).
- The confirmation watcher can miss a submit followed by closing the browser within about 1 s; `mark-submitted` is the fallback (T-48).
- Truncating the newest audit records is not detected, and on Windows owner-only permissions are not enforced (T-46).
- Headed permission-prompt blocking is verified by hand only (A07); headless Chromium denies prompts whatever the profile says.
- Matching of sensitive and honeypot fields is on English labels (T-43, T-45).
- Editing a plan value in the UI is not offered, and no `ui` command starts the server yet.
