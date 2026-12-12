# Learnings Log
Newest first. Recurring learnings get promoted to rules in CLAUDE.md.

## 2026-12-12: registry credential check does not see keys that live only in .env
- Context: T40, opt-in Adzuna and Reed connectors
- What happened: the registry reports `needs_credentials` for a key set only in `.env`, because the registry reads `os.environ` while `Settings` also reads `.env`
- Root cause: two configuration readers with different sources
- Lesson: pass the merged environment (settings plus `.env`) to the registry, and test the case where a key is only in `.env`
- Action taken: none yet; T57 (CLI) must build the environment from settings
- Tags: #config #connectors

## 2026-12-12: a feed can return empty descriptions when the language parameter is missing
- Context: T35, recording the Personio XML feed fixture
- What happened: without `language`, the recorded tenant returned empty `<jobDescriptions>` (44 KB against 570 KB), so omitting the parameter loses descriptions, not only the language
- Root cause: the feed's content depends on a request parameter that its output never states
- Lesson: request the language explicitly and record it; let enrichment language detection decide the real language, since a German tenant can still answer in German
- Action taken: the connector sends `language=en` and stores `payload["language_requested"]="en"`
- Tags: #connectors #personio #data

## 2026-12-12: ats-scrapers hides detail-fetch errors, including policy violations
- Context: T33, SmartRecruiters, where the listing has no description and each posting needs a detail GET
- What happened: the library swallows `ScraperError` (including our `BridgeError`) on per-posting detail fetches, so a 404, rate limit or PolicyViolation yields a posting with no description rather than a failed fetch
- Root cause: the library treats detail fetches as optional
- Lesson: acceptable for description bodies, but it also hides a PolicyViolation on that path, so test that path separately
- Action taken: accepted and noted; extends the T29 entry above
- Tags: #connectors #ats-scrapers

## 2026-12-12: structured workplace type must win over the remote flag
- Context: T30 (Greenhouse) and T32 (Ashby), mapping vendor fields onto `RawPosting`
- What happened: `workplace_type_raw` falls back to `remote` when only `is_remote` is set, but Ashby can report `workplaceType` Hybrid with `isRemote` true; `work_model` reads only `workplace_type_raw`
- Root cause: two vendor fields can disagree, and the fallback applies only when the structured value is missing
- Lesson: prefer the structured workplace type; use the remote flag only when it is absent; `isRemote: false` carries no information and is not sent
- Action taken: `mapping.job_fields` (shared by the ATS connectors) implements this; T31 and T32 reuse it
- Tags: #connectors #ats #work-model

## 2026-12-12: Workable redirects and empty 200 responses
- Context: T34, Workable connector
- What happened: `www.workable.com/api/accounts/{sub}` redirects to the widget host; many unknown slugs answer 200 with a tiny empty body instead of 404 (`trustpilot`, `monzo`); hidden widget places are dropped, so a location may be country-only or missing
- Root cause: vendor behaviour differs from what its API suggests
- Lesson: on sources with a host allowlist, never follow redirects; treat a 200 with an empty body as an empty board, not a found one
- Action taken: the connector calls `apply.workable.com` directly; the base marks such boards incomplete
- Tags: #connectors #workable

## 2026-12-12: CI can only be validated structurally before the first push
- Context: T03, writing the GitHub Actions workflow with no remote
- What happened: nothing can execute the workflow locally. Floating tags (`@v4`) are not acceptable for supply-chain reasons (T-29), and several actions had newer majors than remembered.
- Root cause: action versions drift quickly; annotated tags need a second API call to reach the commit SHA
- Lesson: resolve tags with `gh api repos/<o>/<r>/releases/latest` then `git/ref/tags/<tag>` (and `git/tags/<sha>` when the type is `tag`); validate with `uvx --from actionlint-py actionlint.exe` plus a pytest that asserts jobs, steps and SHA pins
- Action taken: `tests/unit/test_ci_workflow.py`, plan section 12 item 6
- Tags: #ci #supply-chain

## 2026-12-12: pre-commit hooks on Windows (gitleaks, mypy, ruff alias)
- Context: T02, running `pre-commit run --all-files` on a Windows dev machine
- What happened: the gitleaks hook is `language: golang`; pre-commit downloaded a Go toolchain and compiled it, which worked but took about 10 minutes on first run (cached afterwards). The upstream `ruff` hook id is a legacy alias for `ruff-check`. The `mirrors-mypy` hook runs in an isolated env without pydantic, so strict mypy would fail on the pydantic plugin.
- Root cause: hook environments are isolated from the project's venv
- Lesson: use `ruff-check`, and run mypy as a `repo: local` hook through `uv run` so it sees project dependencies. CI also runs gitleaks as an action, so the local hook is a convenience, not the only gate.
- Action taken: `.pre-commit-config.yaml` updated accordingly
- Tags: #tooling #windows

## 2026-07 (carried over from JobForge v0.x): fuzzy dedup must exclude title from shingles
- Context: MinHash near-duplicate detection across boards
- What happened: including the job title in shingles pushed Jaccard for true duplicates below threshold
- Root cause: boards rewrite titles far more than descriptions (measured, not guessed)
- Lesson: measure similarity distributions on labelled pairs before choosing features/thresholds
- Action taken: title excluded from shingles; re-validate in the dedup EXP
- Tags: #data #dedup

## 2026-07 (carried over): dual import paths load modules twice
- What happened: `jobforge.X` and `src.jobforge.X` were imported as separate modules, breaking test DB isolation
- Lesson: one import root only (src layout, installed package); enforce with ruff/pytest config
- Tags: #testing #python

## 2026-12-12: BeautifulSoup tree edits are quadratic on deep nesting
- Context: HTML-to-text for untrusted postings (T23)
- What happened: Inserting separators with `insert_after` on 10,000 nested tags took 11 s and 29 s at 20,000; parsing and `get_text` were fast
- Lesson: Test hostile nesting depth for every parser of untrusted input; prefer the stdlib event parser for text extraction
- Tags: #python

## 2026-12-12: Alembic autogenerate bakes in the dialect it ran on
- Context: baseline migration (T17), generated against an empty SQLite database
- What happened: Boolean `server_default=true()` was rendered as `sa.text('1')` and the custom `UtcDateTime` as a reference to `atalanta.storage.types`; the first would fail on PostgreSQL (boolean column, integer default) and the second ties the baseline to application code
- Lesson: Treat autogenerate output as a draft: use `sa.true()`/`sa.false()` and plain SQLAlchemy types in migrations, and keep a test that diffs the migrated schema against the table metadata so drift is caught
- Tags: #alembic #postgres

## 2026-12-12: ats-scrapers retries and swallows exceptions we route through it
- Context: bridging the library onto our shared HTTP client (T29)
- What happened: Any exception raised by a custom transport that is not a `ScraperError` is retried three times by the library's own loop (on top of our retries) and then wrapped; some of its helpers also swallow errors on purpose (HEAD page checks, the Greenhouse board-name lookup). `LeverScraper` does not even accept `transport` in its constructor.
- Root cause: The library assumes it owns retries and treats everything outside its hierarchy as a network blip.
- Lesson: Carry our typed errors inside a `ScraperError` subclass and map them back at the adapter boundary; set `transport` as an attribute; read each scraper's source for extra hosts and methods before declaring `allowed_hosts`.
- Action taken: `BridgeError` and `map_error` in `connectors/ats/bridge.py`; GET-only bridge so unsupported calls fail closed.
- Tags: #connectors #ats-scrapers

## 2026-12-12: pg8000 reports CHECK violations as ProgrammingError
- Context: running the storage suite on PostgreSQL for the first time (T18)
- What happened: 38 of 41 PostgreSQL tests passed unchanged, but a test expecting `IntegrityError` for a violated CHECK constraint failed: pg8000 maps only SQLSTATE 23505 (unique) to IntegrityError and everything else, including 23514 (check), to ProgrammingError.
- Root cause: driver-specific exception mapping, not a database difference.
- Lesson: assert on the constraint name and accept both classes in cross-backend tests; do not catch these classes in application code to mean "constraint violated".
- Action taken: the test accepts both and matches on `pii_stripped`.
- Tags: #postgres #testing

## Template
## YYYY-MM-DD: <short title>
- Context:
- What happened:
- Root cause:
- Lesson:
- Action taken:
- Tags:
