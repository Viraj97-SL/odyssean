# ADR-0015: Apply orchestration as three tiers under a rule-based supervisor
- Status: Accepted
- Date: 2026-12-20
- Deciders: Repo maintainer (asked for the design and waived the stop gates, SPEC-006 A3)
- Related: [SPEC-006](../specs/SPEC-006-apply-orchestration-and-it-roles.md) FR-6 to FR-19; ADR-0014

## Context
Assisted apply could plan only for sites with a public form schema (Greenhouse). The maintainer asked for scripts first, LLM-assisted mapping second and a browser agent third, under a supervisor, with shared memory, and for an opt-in automatic submission for their own applications.

## Options considered
### Option A: Rule-based supervisor and analyser over three tiers, state in the existing SQLite store
Pros: every decision is reproducible and tested without a model; no new service; the whiteboard and the audit log explain each step. Cons: the supervisor cannot reason about a failure the rules do not name.
### Option B: A model-driven supervisor that plans and delegates
Pros: can adapt to unforeseen failures. Cons: cost and latency on every job, decisions that cannot be replayed, and a new prompt-injection path from posting text into control flow. No experiment shows it decides better.
### Option C: A third-party agent framework with Redis and a vector database
Pros: ready-made pieces. Cons: several new dependencies and services for a single-user local tool (ADR-0014 weighed the same trade-off).

## Decision
Option A.
- Tiers report one event shape; the analyser's rules decide escalate, retry once, stop or hand to the user.
- Whiteboard and memory live in the owner-only CV store. Redis and similarity search are deferred until measured need.
- A CAPTCHA, bot check or sign-in page is handed to the user at every tier. Nothing solves, evades or retries one, and `ChallengeHandler` ships with the human hand-over only.
- Automatic approval and submission exist, off by default, set only in the config file. The submit click is the first click in the project and does not go through `ActionGuard`; the checks in `apply/flow/auto_submit.py` are its only authority.
- New dependency: `keyring` (MIT) in the `apply` extra, so site sign-ins live in the OS keyring only.

## Consequences
- CLAUDE.md's "never submit a job application without human approval" no longer holds when `submit_mode = "auto"`; rewording that file is the maintainer's decision (SPEC-006 open question 3).
- Tiers 2 and 3 and automatic submission are tested with a fake model, stand-in pages and local mock forms only. A real-site check and a mapping eval set are follow-ups before any release.
- Revisit if an experiment shows a model-driven supervisor resolves more jobs than the rules at acceptable cost.
