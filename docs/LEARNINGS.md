# Learnings Log
Newest first. Recurring learnings get promoted to rules in CLAUDE.md.

## 2026-12-14: `socket_disabled` blocks loopback too, so lazy connections must open before it
- Context: the offline dedup test (AC-19) on the Postgres leg, SPEC-004 merge
- What happened: `test_rerun_from_clean_matches_without_network[postgres]` errored at setup with `SocketBlockedError`; the SQLite leg passed
- Root cause: pytest-socket's `socket_disabled` blocks `getaddrinfo` even for the IP literal 127.0.0.1, and pg8000 connects lazily, so the connection was first opened after sockets were off; listing the fixture last in the signature did not guarantee otherwise
- Lesson: a test that must run offline should connect first (leave a pooled connection open), then call `pytest_socket.disable_socket()` inside the test and `enable_socket()` in a `finally`; do not rely on fixture order
- Action taken: the test seeds and opens a connection, then disables sockets around the dedup runs
- Tags: #testing #postgres #pytest-socket

## 2026-12-13: two branches each add CV-store migration 0003, so there are two Alembic heads
- Context: wiring the LLM stages and the judge cache on feat/SPEC-002-cv-matching while feat/SPEC-003-assisted-apply added the apply tables to the same CV store (C86 follow-up, LLM wiring)
- What happened: both branches continue from revision `0002` and the SPEC-003 one is named `0003`; merged as is, Alembic reports multiple heads and `migrate_cv_store` cannot pick one. A test that lists the store's tables (`CV_TABLES`) also changes on both sides
- Root cause: a linear migration chain with a shared integer naming scheme, extended in parallel
- Lesson: give a revision from a parallel branch a distinctive id (`0003_judge_cache`), say in its docstring and in the task note which revision it must chain after, and fix `down_revision` in the merge commit; the schema-drift test (`compare_metadata`) then proves the merged chain matches the table definitions
- Action taken: `0003_judge_cache.py` first had `down_revision = "0002"` with the merge instruction in `docs/plans/notes/LLM-wiring.md`; DONE in the merge of SPEC-002 into SPEC-003: `down_revision = "0003"`, single head, `CV_TABLES` covers both sides
- Tags: #alembic #merge #cv-store

## 2026-12-13: an optional stage that maps consent refusal to "skipped" hides the exit-3 contract
- Context: reaching the field proposer, judge and rephrase from the CLI (C40, C55, C61 wiring)
- What happened: `guarded_complete` turns `ConsentRefusedError` into a `skipped` stage (right inside a run that must not fail), so enabling a stage with no consent exited 0 and the user saw nothing about consent
- Root cause: one error-to-status mapping served two contracts: "the run goes on" for a stage and "exit 3 and show the consent text" for the CLI
- Lesson: check consent once, up front, in the service entry point, before any file is stored or any work is done; keep the in-stage mapping as the second line of defence; test the CLI with no terminal, since an interactive prompt hides the refusal path
- Action taken: `services.llm.require_consent`; `tests/e2e/test_cli_llm_consent.py`
- Tags: #privacy #consent #cli

## 2026-12-13: a red-team oracle that passes because the gate blocked the call proves nothing
- Context: adding the field proposer to the red-team runner (C68 follow-up)
- What happened: the first version passed on every case, but a probe showed zero provider calls: the default gate refused the prompt (no name model, the name still in the body), so the injected proposals never reached the verifier
- Root cause: a fail-closed component upstream of the thing under test makes "no change" trivially true
- Lesson: for each containment oracle also assert that the dangerous input reached the stage (a call was made, the proposals were dropped by the verifier); give the harness a stand-in name detector so the gate lets the prompt through
- Action taken: `test_the_proposer_oracle_is_not_vacuous`; gullible stand-ins for each stage show every oracle can fail
- Tags: #redteam #testing #llm

## 2026-12-13: forms worked in tests and failed in the browser: `Referrer-Policy: no-referrer` sends `Origin: null`
- Context: first real-browser run of the local UI (C80)
- What happened: every form POST was refused with "Cross-origin request refused" in Chromium although the Starlette `TestClient` suite passed
- Root cause: with `Referrer-Policy: no-referrer`, Chromium sends `Origin: null` on same-origin form posts, which the CSRF check rightly refuses; `TestClient` sends no `Origin` at all
- Lesson: only a real browser finds this class of bug; keep a headless-browser flow test for any CSRF or header policy; use `same-origin`, which still sends nothing cross-origin
- Action taken: policy changed (CSP untouched), header test updated, browser flow test added
- Tags: #ui #csrf #browser

## 2026-12-13: a redirect that appends `?notice=` to a URL that already has a query
- Context: Save and Dismiss on the matches page (C80)
- What happened: the redirect became `/matches?view=active?notice=...`, so the `view` value contained the notice and the page answered 422
- Root cause: string concatenation of a query onto a path that may already carry one
- Lesson: build redirects with a helper that joins with `&` when a query exists (or use URL builders), and cover it with a unit test for both shapes
- Action taken: `redirect()` fixed with a unit test
- Tags: #ui #bug

## 2026-12-13: reading order, not the parser, caused most of the PDF loss, and the gain is in-sample
- Context: EXP-009, column-aware text for two-column, sidebar and table CVs (C81)
- What happened: pdfplumber reads a page row by row across the gutter, so two columns interleave; a left-column line can also run into the gutter, so cutting at the gutter middle splits words. Reading each column in turn, cutting at the gutter end, reading a large first line (the name) first and reading table rows cell by cell took field accuracy from 0.54 to 0.93 and the hallucination rate from 0.25 to 0.00
- Root cause: the extractor's reading order, not the field rules; the remaining 0.067 is the address definition (truth has the street, CV and parser have street and city), left as it is
- Lesson: look at the extractor's text for the worst template before touching the parser; report the numbers as in-sample, because the generator that makes the CVs and the truth is ours, and the Docling, pypdfium2 and GLiNER arms were not run; update a baseline only when the target improves and nothing regresses beyond tolerance
- Action taken: EXP-009 records the light arms and what was not run; baselines updated under that rule
- Tags: #cv-parse #eval #pdf

## 2026-12-13: remove the browser profile only after the driver has exited, and never probe a pid on Windows
- Context: A07, A55: throwaway profile lifecycle and the captcha-stop e2e test
- What happened: `test_captcha_stop` errored at teardown: the fixture deleted the throwaway profile while Chromium still held `chrome_debug.log`, and Windows raised `PermissionError`; separately, `os.kill(pid, 0)` is not a safe liveness probe on Windows
- Root cause: Windows will not delete a file an open process holds, and a pid probe can signal the wrong thing
- Lesson: enter the profile as a context outside `sync_playwright` so cleanup runs after the driver stops (the production closer already did); detect a crashed run with an OS file lock held for the run (msvcrt on Windows, fcntl elsewhere) and sweep only `run-*` directories that carry our marker file; 20 consecutive full-file runs now pass
- Action taken: fixture order fixed in `apply_harness.py` and two other e2e files; lock-based sweep in `profile_dir.py`
- Tags: #windows #playwright #testing

## 2026-12-13: Playwright's sync API only dispatches page events while you call it, and leaves an event loop running in its thread
- Context: A37 wiring and A55: confirmation watcher and the service layer
- What happened: `page.on("request")` handlers fire only while the tool calls the page API, so a confirmation watcher must tick (every second) and a user who submits and closes the browser within about 1 s is missed; `asyncio.run` raised in the same thread because the sync API keeps a loop alive
- Root cause: the sync API pumps events from inside its own calls and runs on a loop in the calling thread
- Lesson: poll on the main thread (the browser API is single-threaded) with the Enter key read on a helper thread, plus one last tick at the end; run coroutines on a worker thread when the thread already has a running loop; document the 1 s gap in THREAT_MODEL T-48 and leave `mark-submitted` as the escape hatch
- Action taken: `ConfirmationWatcher.tick`, a worker-thread helper in `cli/apply.py`
- Tags: #playwright #asyncio #apply

## 2026-12-13: a static ban on write verbs shapes the design: observe the user's POST, never make one
- Context: A08, A09, A37: no-submit proofs and confirmation evidence
- What happened: the static tests forbid attributes named `submit` or `requestSubmit`, write-method strings, `auth=` and credential header names anywhere in the apply package, and `ActionGuard` has no click, press or evaluate verb at all (a custom widget is opened inside `select_option` or `check`); confirmation evidence therefore had to come from a page-initiated POST seen as a browser request event, never from a tool click
- Root cause: a safety property that is only a convention erodes; one that a scan can falsify does not
- Lesson: make the forbidden thing impossible to express, prove it with an AST scan, and design observers (the watcher, the confirmation rule) around reading what the user did; the cost is that an element the page wires to submit through JavaScript but that looks like a plain option cannot be recognised statically, so the user-only-submits design and the e2e never-submits test remain the backstop
- Action taken: `test_no_submit_call_exists_in_apply_source`, `apply/readonly.py`, `tests/e2e/apply/test_never_submits.py`
- Tags: #safety #testing #apply

## 2026-12-13: Playwright does not route the hops of a redirect chain, so a redirect to an off-list host is detected after it is sent
- Context: A04: navigation guard wiring
- What happened: `route.continue_`, `fallback` and `fetch` with `fulfill` all skip redirect hops (verified), so redirects can only be judged at the `request` event
- Root cause: Chromium follows redirects inside its network stack; Playwright only sees the first hop of a navigation
- Lesson: judge redirects at the `request` event, send the page to `about:blank` and end the run as `failed` (`left_allowlist`); preventing the hop would need `route.fetch(max_redirects=0)` for every navigation, which swaps Chromium's network stack for Playwright's (different TLS and header fingerprint, bot-wall risk) and was refused
- Action taken: THREAT_MODEL T-44 states the residual risk
- Tags: #playwright #security

## 2026-12-13: two branches each claimed Alembic revision 0002 in the CV store, giving two heads
- Context: A10: apply tables in the CV store, after the SPEC-002 sync
- What happened: the apply branch added `0002_apply_tables` while SPEC-002 added `0002_job_mark`; after the merge alembic saw two heads
- Root cause: revision numbers in a shared history are claimed by whichever lane lands first; the apply lane took `0002` provisionally (its A10 note says to renumber if SPEC-002 added its own) and both did
- Lesson: chain the later migration onto the earlier one (it became `0003_apply_tables`, revising `0002_job_mark`); when two lanes share a migration history, agree the next number first, and keep each migration self-contained so renumbering is a one-line change
- Action taken: `33efe5d`; a test that upgrades from `0001` keeping CV rows with a pre-migration snapshot
- Tags: #alembic #merging

## 2026-12-13: EXP-017: LangGraph passed the same conformance suite but added weight and no recovery benefit
- Context: A62, A63: hand-written flow against a LangGraph prototype
- What happened: both flows passed 8 of 8 conformance tests; the LangGraph module was 167 lines against 128 (+30%), its import took about 1.7 s against about 4 ms, it added 15 packages and about 12 MB (including `langsmith`, a telemetry client), and the median time of an 8-call path was within noise (about 230 against 246 ms)
- Root cause: the safety properties (transition table, expected-state guard, audit chain, store) sit in `StateMachine` and the store, not in the orchestrator, so a graph library adds sequencing only
- Lesson: keep the hand-written flow as the default and LangGraph out of the base install; the prototype stays behind the `apply-langgraph` extra for re-running; the decision is the maintainer's (ADR-0005 accepted 2026-12-14). Limits: one machine, one prototype by the baseline's author, no timeout scenario, no checkpointer-backed variant; revisit if the flow gains real branching
- Action taken: `docs/experiments/EXP-017.md`, `docs/adr/0005-apply-orchestration.md`
- Tags: #experiment #langgraph #apply

## 2026-12-13: the shared conformance suite and the fixture-truth tests catch drift that unit tests miss
- Context: A14, A32, A39, A17
- What happened: the conformance suite caught a wrong audit event name in the LangGraph `conclude`; the mock-form truth test caught "start date" being read as a notice period (it matched employment start dates); a naive multipart parser counted an empty file part as filled; `el.labels[0]` of a radio inside a question-wide label returned the outer question
- Root cause: each of these only fails on realistic structure, not on hand-made inputs
- Lesson: run every classifier and mapper over the whole fixture pack with ground truth, and keep one suite that every implementation of a protocol must pass
- Action taken: `test_every_field_has_truth_label`, `FlowConformance`, `test_blank_file_part_does_not_satisfy_required_file`
- Tags: #testing #fixtures

## 2026-12-12: pin the weekly image with a numeric USER and check it without a Docker daemon
- Context: T78, Dockerfile for the weekly job on a Windows dev machine
- What happened: the Docker client is installed but no daemon runs, so the image could not be built locally; `uvx hadolint-py` installs the binary as `hadolint.exe`; hadolint DL3066 wants a numeric USER
- Root cause: local tooling cannot run the build, and Windows names the binary differently
- Lesson: lint the Dockerfile with hadolint and structural tests locally; run the real build in CI (`pytest -m docker`); use a numeric USER (uid 10001)
- Action taken: CI `docker` job added (not yet run on GitHub)
- Tags: #docker #ci #windows

## 2026-12-12: an API key can be rejected on the first call; test the pipeline with fakes until it is proven
- Context: T76, freezing silver golden sets with the legacy project's Gemini key
- What happened: the first call returned `400 API_KEY_INVALID`; the value had the usual shape and carriage returns were already stripped, so it looks revoked or rotated; the same session found `test_unimplemented_command_exits_one` stale (it fails on the base commit too)
- Root cause: the key is rejected by the API, not by our code; a stub-exit test breaks when its stub is implemented
- Lesson: validate a provider key with a cheap call (model listing) before building on it; build and test labelling with fake models; freeze only after a live run; when a stub is implemented, move its exit test to a command that is still a stub
- Action taken: frozen sets not created; blocked on a maintainer key; the stale test is not changed
- Tags: #llm #eval #testing

## 2026-12-12: a naive synthetic load can merge almost everything
- Context: T79, 100k-job perf load for NFR-1
- What happened: the first generator repeated company, role and city combinations, so dedup merged 99% of jobs and the run was discarded
- Root cause: the synthetic data contained far more real duplicates than the planted ones
- Lesson: check the merge rate of a synthetic load before timing it; plant duplicates deliberately (here every tenth repeats the one before) and assert the merged count exactly (10,000)
- Action taken: generator rewritten; 100k run recorded in PLAN section 12 item 81
- Tags: #perf #dedup

## 2026-12-12: the employer name leaks into skills, and the dedup signature misses location
- Context: T74, baseline metrics harness on the sanity subsets
- What happened: postings say "X is hiring" and the skills extractor reads the employer name ("Snowflake Analytics Ltd" yields Snowflake); dedup merged same-role postings in different cities (pair precision 0.75, 4 of 4 false merges) because shingles cover company plus the first 200 description characters
- Root cause: enrichment text includes the employer name; the shingle window does not include location
- Lesson: mask the employer name before skill extraction and test location in the dedup signature (EXP-001 to decide); keep a leak counter in the harness
- Action taken: the harness reports skills F1 as extracted and with the name removed, plus `skills_employer_leak_count`; no code change yet
- Tags: #enrichment #dedup #metrics

## 2026-12-12: matplotlib keeps out-of-range tick labels, and batch charts need no pyplot
- Context: T64 and T66, snapshot charts and validation
- What happened: tick labels for ticks outside the axis limits are never drawn but still report as visible, so a naive overlap check flags false collisions; building `Figure` without pyplot and rendering with `FigureCanvasAgg` works headless with no global state
- Root cause: matplotlib keeps layout objects that are not rendered
- Lesson: exclude out-of-range ticks before an overlap check; build figures without pyplot for batch output
- Action taken: check excludes out-of-range ticks; `test_real_charts_pass_the_gate` runs on real charts
- Tags: #charts #matplotlib

## 2026-12-12: one Jinja environment for HTML and text
- Context: T65, email and LinkedIn templates
- What happened: an autoescaping environment for HTML also escapes the plain-text version, so `&` shows as `&amp;`
- Root cause: escaping is an environment setting, not a template setting
- Lesson: use separate HTML (autoescape on) and text (autoescape off) environments; use `StrictUndefined` so a missing variable fails the build instead of rendering blank
- Action taken: both environments in the snapshot renderer
- Tags: #email #jinja2

## 2026-12-12: per-tenant hosts come from the employer list, not a fixed allowlist
- Context: T57, CLI wiring of the runner and Personio
- What happened: Personio tenants are `<slug>.jobs.personio.de`, so no fixed host list works; the runner refused the connector for lacking `allowed_hosts`; CLI tests needed the same fake web
- Root cause: the host set depends on configured employers
- Lesson: let a connector derive its hosts from the employers (`hosts_for`); reuse `tests/web_fixtures.py::RecordedWeb` (fake clock) for CLI tests instead of the network; `make_http_client` is the test seam
- Action taken: additive runner change; tests in `test_cli_pipeline.py`
- Tags: #connectors #testing

## 2026-12-12: raw rows double as the per-run seen record, so raw retention must outlast the run cadence
- Context: T47, job lifecycle
- What happened: `raw_posting` is written per sighting, so the previous run's rows show what was seen; with retention shorter than the run cadence the previous run disappears and large drops stay held back
- Root cause: a stage uses raw rows as history
- Lesson: keep raw retention longer than the run cadence when a stage reads raw history; holding back is the safe failure
- Action taken: noted as a follow-up; large drops fail safe
- Tags: #lifecycle #storage

## 2026-12-12: registry credential check does not see keys that live only in .env
- Context: T40, opt-in Adzuna and Reed connectors
- What happened: the registry reports `needs_credentials` for a key set only in `.env`, because the registry reads `os.environ` while `Settings` also reads `.env`
- Root cause: two configuration readers with different sources
- Lesson: pass the merged environment (settings plus `.env`) to the registry, and test the case where a key is only in `.env`
- Action taken: done in T57; `wiring.credential_environ` merges the `.env` values into the registry environment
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
- What happened: Boolean `server_default=true()` was rendered as `sa.text('1')` and the custom `UtcDateTime` as a reference to `odyssean.storage.types`; the first would fail on PostgreSQL (boolean column, integer default) and the second ties the baseline to application code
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

## 2026-12-13: logging was never configured
- Context: a weekly run on Railway printed nothing for 30+ minutes except WARNING lines from a library.
- What happened: `configure_logging` existed and was tested, but no production code called it. Python's last-resort handler prints WARNING and above only, so every INFO line was dropped.
- Root cause: a helper with unit tests but no test that the CLI wires it.
- Lesson: test the wiring, not only the helper: one CLI-level test that an INFO line reaches stderr.
- Action taken: root CLI callback configures logging; `test_run_logs_progress_at_info_through_the_cli`.
- Tags: #logging #cli

## 2026-12-13: a 12 hour lease and a heartbeat after fetch
- Context: a redeploy killed the container mid-run; the next run was refused for 12 hours.
- Root cause: `finally` never ran on SIGKILL, the lease was 12h and only extended after the fetch phase.
- Lesson: a lock's lifetime must be short and renewed by something independent of the work (a heartbeat thread), and takeover must mark the dead run so it can be resumed.
- Action taken: 30 minute lease, `_KeepAlive` thread, takeover marks `abandoned`, `runs unlock --force`.
- Tags: #locking #railway

## 2026-12-13: a circular import and a test-environment quirk
- Context: `tests/unit/test_runner.py` failed at collection; later `test_single_import_root` failed under `python -m pytest`.
- Root cause: `pipeline.report` imported exit codes from `cli`, whose package imports `wiring`, which imports the runner. Separately, `python -m pytest` puts the repo root on `sys.path`, so `src.odyssean` imports as a second package.
- Lesson: shared constants belong in a leaf module; run `pytest` (not `python -m pytest`) for the layout test.
- Action taken: `odyssean/exit_codes.py`. The layout failure is environmental and unchanged.
- Tags: #imports #testing

## 2026-12-15: pytest-socket blocks loopback getaddrinfo
- Context: SPEC-005 lanes run replay and agent tests with sockets disabled and only loopback allowed.
- What happened: with `socket_disabled`, name resolution is blocked even for 127.0.0.1, so a client that resolves a host (or connects lazily, as pg8000 does) fails inside the test. The same behaviour first showed in the SPEC-004 Postgres dedup test (commit 74dab9f).
- Root cause: pytest-socket blocks `socket.getaddrinfo` as well as `connect`; an allowed host list does not cover every resolution path.
- Lesson: open connections before disabling sockets, or use a literal IP address, and pass `--allow-hosts=127.0.0.1,localhost` where loopback is needed.
- Action taken: the agent-suite CI job runs with `--disable-socket --allow-hosts=127.0.0.1,localhost`; the eval gate patches `getaddrinfo` itself to prove replay is offline.
- Tags: #testing #sockets

## 2026-12-15: mypy and pytest ran out of memory with three parallel agents
- Context: three agents worked in separate worktrees on a 7.7 GB machine.
- What happened: mypy over `src` and full pytest runs exhausted memory when they overlapped.
- Root cause: each worktree starts its own mypy and test processes, and they add up.
- Lesson: in a lane run only the targeted tests plus ruff and mypy; run the full suite once, at merge. Never use `-n` on this machine.
- Action taken: lane briefs say "targeted tests only, full suite once at merge".
- Tags: #tooling #memory

## 2026-12-15: the labelling static guard forced the experiment runners out of the labelling package
- Context: the no-generated-labels guard scans every module directly under `odyssean/evals` and fails if one imports `odyssean.llm`, `enrich` or `match`.
- What happened: the experiment lane's `retrieval_arms` and `run` modules sat in that folder and imported `llm` and `match`, so the guard failed.
- Root cause: the guard is by path, so anything placed there inherits the restriction. That is its purpose; the runners were in the wrong place.
- Lesson: keep model code out of the labelling modules; experiment runners go in `odyssean.evals.experiments`.
- Action taken: both modules moved with imports updated and no test logic changed (commit e794dad).
- Recurrence at the merge head 941e49f: the same guard failed again, because `odyssean/evals/enrich_runner.py` (imports `odyssean.enrich`) and `odyssean/evals/gate.py` (imports `odyssean.llm.recording`) sat directly under `odyssean/evals`. Fixed: both moved into `odyssean.evals.experiments` with imports updated and no behaviour or guard change; `tests/unit/evals/test_no_generated_labels.py::test_no_llm_import_no_preselect` passes again.
- Tags: #evals #architecture

## 2026-12-15: two lanes added the same CLI group
- Context: parallel lanes each registered a Typer group of the same name.
- What happened: the lanes could not both own it, so the merge combined them into one group.
- Root cause: two branches created the same group without seeing each other.
- Lesson: when lanes run in parallel, name one owner of each command group up front; others add commands to it.
- Action taken: merged into one group; later commands register on it.
- Tags: #cli #merging

## 2026-12-15: the MCP SDK is 2.x, and its server class is MCPServer
- Context: the plan for the read-only MCP server assumed the 1.x `FastMCP` API.
- What happened: the current SDK is 2.x and exposes `mcp.server.mcpserver.MCPServer`; `FastMCP` is the 1.x name.
- Root cause: examples and memory describe 1.x.
- Lesson: read the installed package's own API before writing against it, and pin the lower bound so the code is never run against the older major.
- Action taken: extra `mcp` is pinned `>=2.3,<3` ([note](plans/notes/mcp-sdk.md)).
- Tags: #mcp #dependencies

## 2026-12-20: the first live run with every feature on found four defects the tests could not
- Context: SPEC-006 was merged with its unit tests green on mock forms and stand-in models. A run on 9,918 real postings with a real provider had not been done.
- What happened: (1) every CV-facing LLM stage was refused with `model_missing`, because no name model was pinned, so those stages had never run; (2) with a model installed the gate refused the prompt for a leftover house number; (3) no Greenhouse posting could be planned, because all 4,862 are stored with no `apply_url`; (4) dense search over the store took 909 s per query, because vectors were not kept between runs. Separately, PR #13 was merged while its three test jobs were failing at the type check over `tests`, so the SPEC-006 tests had not run in CI.
- Root cause: features were reported as built on the strength of unit tests with doubles. The doubles gave every job an `apply_url`, injected a gate with a detector, and embedded a handful of postings.
- Lesson: a feature is not done until it has run once on real data with the real optional pieces installed. Run the same checks CI runs (`mypy src tests scripts`), not the shorter local command, and do not merge on red.
- Action taken: name model pinned and wired to the gate; house number redacted with the street; apply falls back to the posting link; posting vectors kept on disk; measured results in the README. Follow-up proposed: correct the type-check command in CLAUDE.md to include `tests scripts`.
- Tags: #apply #privacy #matching #ci

## Template
## YYYY-MM-DD: <short title>
- Context:
- What happened:
- Root cause:
- Lesson:
- Action taken:
- Tags:
