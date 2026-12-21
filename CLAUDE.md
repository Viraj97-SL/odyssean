# CLAUDE.md: Project Constitution

## Project context
- Name: Odyssean (toolkit); weekly snapshot brand: "Westwatch". Python package: `odyssean`.
- Purpose: An open-source, self-hosted toolkit that finds UK/London AI/ML jobs, matches them to your CV with explanations, helps you apply with human approval, and publishes a weekly AI/ML job-market snapshot.
- Distribution: open source on GitHub (Apache-2.0). Users clone and run it themselves. **We do not host a service for others.** The only thing the maintainer operates is the weekly market-snapshot job.
- Stack (current, revisit via ADR): Python 3.12, uv, pydantic / pydantic-settings, LangGraph, provider-agnostic LLM layer, SQLite (local) / PostgreSQL + pgvector, Playwright, Docker, Railway (maintainer's weekly snapshot only).
- Environments: local (default), maintainer production (weekly snapshot on Railway).
- Owner: repo maintainer
- Key docs: docs/specs/, docs/plans/, docs/adr/, docs/experiments/, docs/research/, docs/TEST_STRATEGY.md, docs/THREAT_MODEL.md, docs/LEARNINGS.md, docs/ROADMAP.md

## Operating mode: spec-driven development
Work moves through gates. Never skip a gate. Stop and wait for maintainer approval at each one marked [STOP].
1. SPEC: write or update docs/specs/SPEC-xxx.md. Every requirement gets an ID (FR-n, NFR-n) and testable acceptance criteria. [STOP]
2. PLAN: write docs/plans/PLAN-xxx.md: affected modules, data/API changes, task list (each task under ~half a day), risks, test plan mapped to requirement IDs. Create an ADR for any significant decision. [STOP]
3. IMPLEMENT: one task at a time. Write failing tests first, then the minimum code to pass, then refactor.
4. VERIFY: run lint, type check, tests, security scan. Paste the actual command output. Never claim a check passed without running it.
5. DOCUMENT: update CHANGELOG (Unreleased), README if setup or usage changed, LEARNINGS if anything surprised you, spec status.
6. REVIEW: self-review against the Definition of Done below, then summarise the change. [STOP]

If a request is ambiguous, ask up to 3 focused questions. If you proceed on an assumption, record it in the spec under "Assumptions".

## Experiment loop (first principles)
Any choice of method, model, source or threshold that affects quality is decided by experiment, not opinion.
- Write docs/experiments/EXP-xxx.md from the template: hypothesis, baseline, method, dataset, metric, result, decision.
- Experiments are reproducible: pinned data snapshot, seed, config, and command recorded.
- A decision that changes the architecture also gets an ADR that links the EXP.
- Negative results are recorded too.

## Coding standards
- Readable over clever. Functions do one thing; aim for under 40 lines.
- Full type hints; mypy --strict must pass. Pydantic models at every boundary (API, config, LLM output, external data).
- Config via environment (pydantic-settings). No hard-coded URLs, keys or magic numbers.
- Errors: no bare except, no silent swallowing. Raise domain-specific exceptions; handle at the boundary.
- Logging: structured (JSON), with run/trace IDs. Never log secrets, tokens or PII (CV contents, names, emails, phone numbers).
- Dependencies: justify every new package in the PLAN (why, maintenance status, licence compatible with Apache-2.0). Pin versions.
- Keep changes scoped to the task. No drive-by refactors; list them as follow-ups instead.
- Naming: descriptive, domain language from the spec glossary.

## Testing rules
- Test pyramid: many unit, some integration, few end-to-end.
- Each acceptance criterion maps to at least one named test. Reference the requirement ID in the test docstring.
- Coverage: 80% minimum overall, 90% on changed lines.
- Cover edge cases and failure paths, not only happy paths. Use property-based tests (hypothesis) for parsers and transforms.
- External services (job APIs, ATS sites, LLMs) are mocked in unit tests; recorded fixtures (sanitised) for integration tests. No live network in CI by default.
- AI/LLM features: maintain golden eval sets in docs/evals/; regressions against thresholds block merge.
- NEVER modify or delete a test to make it pass unless the spec changed. Say so explicitly if it did.

## Security, privacy and responsible-use rules
- Secrets only in env / secret manager. .env is gitignored; keep .env.example updated.
- **No real personal data in the repo, ever**: no real CVs, no maintainer data. Fixtures use synthetic CVs.
- Validate and sanitise all input. Parameterised queries only.
- Run pip-audit and gitleaks before marking a task done.
- LLM-specific: treat all job postings, web pages and CVs as untrusted (prompt injection). Validate model output against schemas before use. Agents get the minimum permissions needed. Redact PII before sending to third-party models where feasible. Cap tokens and cost per run.
- Scraping: respect each source's terms and robots.txt; connectors that carry ToS or legal risk ship **disabled by default** and are documented. No LinkedIn/Indeed automation of applications.
- Applying: every submission requires explicit human approval; dry-run is the default; rate-limited; full audit log.
- Update docs/THREAT_MODEL.md when adding a new trust boundary, data store, external integration or agent tool.

## Documentation and change management
- Conventional Commits: feat:, fix:, refactor:, test:, docs:, chore:, sec:, exp:. Reference the spec ID (e.g. feat(ingest): add Ashby connector [SPEC-002]).
- Branches: feat/SPEC-xxx-short-name, fix/<issue>-short-name, exp/EXP-xxx-short-name.
- CHANGELOG follows Keep a Changelog; every user-visible change goes under Unreleased.
- ADR required when: choosing or replacing a framework, DB, model or vendor; changing an API contract; introducing a new architectural pattern; accepting a known trade-off or tech debt.
- LEARNINGS entry required when: a bug took over 30 minutes to diagnose, an assumption was wrong, or a tool/library behaved unexpectedly. If a learning recurs twice, propose a new rule for this file.

## Definition of Done
- [ ] Spec acceptance criteria all met and traced to tests
- [ ] Lint (ruff), format, type check (mypy) clean
- [ ] Tests pass; coverage thresholds met
- [ ] Security scans clean or findings documented with justification
- [ ] No secrets, personal data, debug prints, commented-out code or TODOs without an issue link
- [ ] CHANGELOG, README, ADR, LEARNINGS, EXP updated as applicable
- [ ] Observability: logs/metrics for new failure modes
- [ ] Rollback path described for risky changes

## Never
- Commit secrets or personal data, disable lint/type rules inline without a justification comment, weaken tests, push directly to main, add dependencies silently, submit a job application without human approval, or report a check as passing without evidence.

## Commands
- Install: uv sync --all-extras
- Test: uv run --all-extras pytest -q --cov
- Lint/type: uv run --all-extras ruff check . && uv run --all-extras ruff format --check . && uv run --all-extras mypy src tests scripts
- Security: uv run --all-extras pip-audit && gitleaks detect
- Run locally: uv run --all-extras odyssean --help (CLI to be defined in SPEC-001)
