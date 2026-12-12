# ADR-0001: Architecture and stack (storage, orchestration, LLM layer, packaging/CLI)
- Status: Accepted
- Date: 2026-12-12 (accepted by the maintainer the same day)
- Deciders: Repo maintainer
- Related: SPEC-001 (Approved); PLAN-001; ADR-0002 (snapshot source publication policy), ADR-0003 (ATS connector library); research R-03, R-04; EXP-001 (baseline measurement), EXP-004 (vector backend), EXP-005 (LLM structured-output reliability). EXP IDs are registered in R-00 and not yet written.

## Context
Odyssean is a self-hosted, Apache-2.0 toolkit (CLAUDE.md). Users clone and run it; the maintainer operates only the weekly snapshot job. SPEC-001 requires: SQLite and no paid keys by default (NFR-5, NFR-6), Postgres optional, a deterministic ingestion DAG (fetch, PII strip, normalise, dedup, enrich, store), per-source failure isolation, a Typer-style CLI, and an LLM that is optional and capped.

The v0.x code (read-only reference) shows the starting point:
- Storage: SQLAlchemy sync engine with hand-written SQL and ad-hoc `_ensure_column` migrations, SQLite locally and Postgres on Railway, ChromaDB for RAG.
- Orchestration: a LangGraph `StateGraph` of four nodes (scout, matchmaker, tailor, dispatcher) in about 170 lines. Most of the work inside each node is deterministic or a bounded batch of parallel LLM calls.
- LLM: LangChain `ChatGoogleGenerativeAI` with `GEMINI_API_KEY` as a required setting.
- Entry: `scripts/run_pipeline.py` with argparse (`--scout-only`, `--dry-run`).

The decisions below are all reversible at moderate cost if boundaries are kept clean, so the aim is the simplest option that meets SPEC-001 and leaves a documented exit.

## Decision 1: Storage

### Options considered
#### Option A: SQLite only
- Pros: zero setup, one file, fastest path for self-hosters, trivial backup.
- Cons: the maintainer's weekly job on Railway needs persistence across deploys (a container filesystem is ephemeral unless a volume is attached), single writer, no native vector type, schema drift risk if tied to SQLite quirks.
- Cost: lowest. Risk: forces a rewrite later if Postgres is needed for SPEC-002 vectors or Railway persistence.

#### Option B: SQLAlchemy 2 over SQLite (default) and PostgreSQL (optional), Alembic migrations, raw/clean/curated as separate schemas or table prefixes
- Pros: one code path for both backends (proven in v0.x, which already ran SQLite locally and Postgres on Railway); portable SQL via SQLAlchemy Core; Alembic gives versioned migrations instead of `_ensure_column`; Postgres gives concurrent writers and pgvector for SPEC-002; Railway Postgres matches the existing operation.
- Cons: two backends to test (CI needs a Postgres service); JSON, upsert and date-function dialect differences; SQLAlchemy and Alembic add learning cost for contributors; lowest-common-denominator schema.
- Cost: moderate (CI Postgres, migration discipline). Risk: dialect drift; mitigated by running the whole storage suite on both (SPEC-001 AC-29).

#### Option C: Parquet/DuckDB files for raw/clean/curated, SQLite for run state
- Pros: columnar analytics are very fast for the snapshot; raw layer as immutable files suits reprocessing; no server.
- Cons: two storage technologies; weaker upsert and lifecycle semantics (`first_seen`, `closed_at`); Railway persistence still needs a volume; contributors need to learn DuckDB; no pgvector path.
- Cost: moderate to high. Risk: complexity before we have evidence that SQLite/Postgres analytics are too slow.

#### Option D: PostgreSQL only (including local)
- Pros: single backend; pgvector, full-text search and JSONB are first-class.
- Cons: raises the barrier for self-hosters (needs Docker or a server), conflicts with "runs with SQLite and no paid keys".
- Cost: user friction. Risk: fewer adopters.

### Decision
We choose **Option B**: SQLAlchemy 2 (Core for ingestion and aggregates, ORM only where it simplifies) with Alembic, SQLite by default, PostgreSQL as the supported production backend. Raw payloads (PII-stripped, SPEC-001 FR-15) are stored as JSON text in a `raw_*` table with a retention policy, clean and curated as typed tables. The weekly Railway job uses Railway Postgres, as v0.x already does.

Vector storage is **not decided here**. pgvector (Postgres) and sqlite-vec or an in-process index (SQLite) are the candidates, and SPEC-002 needs one. EXP-004 will compare them on recall, latency and install friction using a synthetic CV-job set. ChromaDB is not carried over.

Evidence and tie-in: brief ("SQLAlchemy 2 with SQLite local default and Postgres+pgvector optional"); CLAUDE.md stack line; ROADMAP stage 6 metrics (reprocess time, query p95) measured by EXP-001; v0.x already demonstrates the dual-backend approach.

### Consequences
- Positive: portable by default; migrations; a clear path to pgvector; matches existing ops.
- Negative / accepted trade-offs: CI complexity (Postgres service); some SQL must be written to work on both; SQLite is single-writer so the weekly job takes a run lock.
- Follow-ups and revisit trigger: revisit toward Option C (DuckDB/Parquet for the curated layer) if `snapshot build` exceeds the 2-minute budget at 100k jobs on the reference laptop (NFR-1) after indexing, or if the raw layer exceeds roughly 5 GB in typical use. Revisit Option D only if two consecutive features need Postgres-only capabilities that SQLite cannot approximate.

## Decision 2: Orchestration (LangGraph vs plain async stages)

### Options considered
#### Option A: Keep LangGraph for the whole pipeline
- Pros: already in use; built-in state passing, conditional edges, checkpointing and human-in-the-loop interrupts that will be useful for assisted apply (SPEC-003); familiar to the maintainer.
- Cons: the ingestion engine is a DAG of deterministic stages, not an agent loop, so graph state and reducers add indirection without a benefit; large transitive dependency tree (LangChain family) that raises install weight, supply-chain surface and upgrade churn; harder to test stages as plain functions; per-source fan-out and failure isolation need custom work either way.
- Cost: low now, ongoing dependency churn. Risk: framework API changes (LangGraph and LangChain move fast), and an install that is heavy for a "no paid keys, light" tool.

#### Option B: Plain async pipeline stages (a small `Stage` protocol, explicit run-state table, `asyncio` with semaphores for fan-out)
- Pros: stages are ordinary typed functions that are simple to unit test; per-source isolation is a few lines (`gather` with typed results); transparent run report; zero extra dependency; resumable via stored stage status (raw layer is the checkpoint); matches the SPEC-001 requirement that no stage needs an LLM.
- Cons: we write and maintain the small runner (retry, backoff, timing, run lock); no free graph visualisation or interrupt/resume for agent steps; risk of re-inventing a workflow engine if we are not disciplined.
- Cost: a few hundred lines of code. Risk: scope creep in the runner; mitigated by keeping it linear with fan-out only.

#### Option C: A workflow engine (Prefect, Dagster, Airflow)
- Pros: scheduling, retries, UI, lineage out of the box.
- Cons: heavy for a self-hosted CLI toolkit, extra services or accounts, and a significant learning cost for contributors; scheduling is already handled by Railway cron or the user's cron.
- Cost: high. Risk: puts an operational burden on every self-hoster.

### Decision
We choose **Option B for the ingestion and snapshot engine** (SPEC-001). Stages are `fetch -> strip_pii -> normalise -> dedup -> enrich -> curate`, run by a small async runner with a persisted run record. LangGraph is **not** a dependency of the core package. It may be used inside an optional extra for genuinely agentic, interrupt-driven steps (assisted apply, SPEC-003) if an experiment shows it beats a hand-written state machine there. That choice is deferred and will be settled by an experiment recorded with SPEC-003 (proposed EXP ID to be assigned) comparing a hand-written approval state machine against LangGraph interrupts on implementation size, testability and failure recovery.

Reasoning: the v0.x graph has four nodes, and the deterministic ingestion work gains little from graph machinery. Making LangGraph optional keeps the base install light (NFR-6) and keeps the core testable without LLM or framework mocks.

### Consequences
- Positive: lighter install, simpler tests, explicit failure handling that fixes the v0.x "swallow every exception" behaviour; fewer breaking upgrades.
- Negative / accepted trade-offs: the maintainer loses LangGraph's checkpointing for ingestion (replaced by raw-layer reprocessing); porting the orchestrator is a rewrite, not a copy.
- Follow-ups and revisit trigger: revisit if the runner grows beyond about 500 lines or needs branching, loops or human-in-the-loop for more than one stage, or if SPEC-003's experiment favours LangGraph. At that point adopt LangGraph for those flows, still behind the `Stage` protocol.

## Decision 3: LLM layer (LiteLLM vs thin own Protocol)

### Options considered
#### Option A: LiteLLM as the universal client
- Pros: one call signature across many providers (including local models); cost tracking and fallbacks included; fast to add providers.
- Cons: large and fast-moving dependency with a wide surface (proxy server features we do not need); provider-specific features (structured output, caching) arrive through its abstraction with lag or quirks; its licence is MIT for the main package but I have not verified the licensing of its enterprise directories, so treat that as unverified until checked; one more supply-chain trust point for a tool that handles users' API keys.
- Cost: low to start. Risk: behaviour changes across versions; hidden retries and cost-accounting differences from our caps.

#### Option B: Thin own Protocol (`LLMClient`) over provider SDKs, with adapters
- Pros: tiny and typed (`complete_structured(schema, prompt) -> Pydantic model`, usage and cost fields); the per-run cap and no-op client (SPEC-001 FR-47) are first-class; only the SDKs the user needs are installed (extras); an OpenAI-compatible adapter covers many hosted and local servers (Ollama, vLLM, LM Studio); output is always validated against a Pydantic schema, which matters because schema-valid is not the same as correct (R-04 reference [45]).
- Cons: we maintain adapters (about 100-200 lines each), track pricing tables ourselves, and re-implement some retry logic; fewer providers at launch.
- Cost: moderate engineering. Risk: adapter drift; mitigated by contract tests with recorded responses.

#### Option C: Keep LangChain chat models (v0.x status quo)
- Pros: already working with Gemini; wide integrations.
- Cons: ties the core to the LangChain dependency tree, which Decision 2 removes from the core; structured-output wrappers differ per provider; abstraction depth hides token usage.
- Cost: lowest short-term. Risk: same churn and weight as Decision 2 Option A.

### Decision
We choose **Option B**: a thin own Protocol (`LLMClient`) with a `NullLLM` default, adapters for Gemini (the maintainer's current provider), an OpenAI-compatible endpoint (hosted or local), and Anthropic, each behind an optional extra. Cost and token accounting, per-run cap and prompt/response redaction hooks live in the shared wrapper, not in adapters. A LiteLLM-backed adapter MAY be added as another extra if users ask for many more providers, because the Protocol makes it a drop-in.

In SPEC-001 no P0 stage calls an LLM, so this decision costs nothing for the MVP and is required before SPEC-002 uses one. EXP-005 will measure structured-output reliability (schema-valid rate and field accuracy on a small extraction task) across the adapters, to decide which adapter is the documented default and whether the cheaper local path is good enough. The direction (thin own Protocol, `NullLLM` default) is accepted now; which adapter is the documented default stays open until that evidence exists for the first LLM-using stage. A cloud adapter is never selected by default (privacy decision D2, THREAT_MODEL T-14).

Evidence and tie-in: brief ("LiteLLM vs a thin own Protocol over provider SDKs"); CLAUDE.md ("provider-agnostic LLM layer", cap tokens and cost per run, validate model output against schemas); R-04 on schema validity versus correctness and on cost-aware cascades (cross-encoder before LLM).

### Consequences
- Positive: no mandatory LLM key (v0.x required `GEMINI_API_KEY`); caps are enforced in one place; small supply-chain surface.
- Negative / accepted trade-offs: we own adapter maintenance and the pricing table; fewer providers until adapters are written.
- Follow-ups and revisit trigger: revisit (adopt LiteLLM as the main path) if we need more than four providers, or if adapter maintenance exceeds about a day per quarter, or if LiteLLM's licence and security posture have been reviewed and look sound.

## Decision 4: Packaging, tooling and CLI

### Options considered
#### Option A: Python 3.12, uv, hatchling `pyproject.toml`, Typer CLI, optional extras, Docker image for the weekly job
- Pros: uv gives fast, locked, reproducible installs (CLAUDE.md commands already assume it); Typer gives typed commands, `--help` and shell completion with little code; extras (`[postgres]`, `[ml]`, `[llm-gemini]`, `[llm-anthropic]`) keep the base light; the same image runs on Railway or any host.
- Cons: uv is relatively new for some contributors (pip fallback must keep working); Typer adds Click as a dependency; extras need disciplined import-guarding.
- Cost: low. Risk: extras misuse breaking the "no paid keys" install; mitigated by a CI job that installs only the base package and runs the SPEC-001 acceptance test.

#### Option B: Keep argparse scripts (`scripts/run_pipeline.py`)
- Pros: no dependency; already written.
- Cons: weaker UX, no subcommands without boilerplate, `pip install` does not expose a command, and 15 commands (SPEC-001 section 8.3) would be hard to keep consistent.
- Cost: lowest short-term. Risk: poor onboarding for self-hosters.

#### Option C: Click directly, or Cyclopts/Fire
- Pros: Click is mature and Typer's base; Cyclopts is lightweight.
- Cons: Click needs more boilerplate for typed options; Cyclopts and Fire are smaller communities.
- Cost: similar. Risk: minor, mostly familiarity.

### Decision
We choose **Option A**: Python 3.12, uv with a committed lockfile, hatchling build backend, `odyssean` console script via Typer, Docker image for the weekly snapshot, and extras for heavy or provider-specific dependencies. Playwright is added later as an extra with SPEC-003; it is not part of the base. Matplotlib is a base dependency because the snapshot is core. The sentence-embedding and cross-encoder stack (needed for the later matching work) lives behind an `ml` extra.

Packaging and CLI choices are low-regret, so no experiment is needed, but dependency choices inside the extras (for example the embedding library and reranker) are settled by EXP-002/003 and SPEC-002 experiments, not here.

### Consequences
- Positive: one-command install and a discoverable CLI; light default; a reproducible Docker build.
- Negative / accepted trade-offs: contributors must learn uv; extras increase CI matrix size; Typer's Click dependency.
- Follow-ups and revisit trigger: revisit if Typer's maintenance stalls or the CLI exceeds roughly 30 commands (then consider grouping into sub-apps or another framework); publish to PyPI only after the name is final (SPEC-001 open question 6).

## Overall consequences and what is deliberately not decided
- Positive: the core engine is light, testable without network or LLM, portable (SQLite, no keys), and keeps clean seams (storage, `Stage`, `LLMClient`, `Connector`) so each decision can be replaced.
- Negative: more code to write than a framework-heavy approach; several seams must be kept honest with contract tests.
- Not decided here: HTTP client library, scheduler (Railway cron is assumed), the embedding and reranker models, the dedup classifier (EXP-002), the skills method (EXP-003), and the vector backend (EXP-004). Each gets its own ADR when chosen.
- Supersession: accepted 2026-12-12 together with SPEC-001 approval; PLAN-001 uses it unchanged. Decision 3 may be split into its own ADR once EXP-005 reports.
