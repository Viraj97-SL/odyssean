# Odyssean

**A self-hosted, local-first toolkit for finding UK AI/ML jobs: policy-checked sourcing, explainable CV matching, and assisted apply where you click Submit unless you switch on automatic submission yourself.**

[![CI](https://github.com/Viraj97-SL/odyssean/actions/workflows/ci.yml/badge.svg)](https://github.com/Viraj97-SL/odyssean/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)
![mypy: strict](https://img.shields.io/badge/mypy-strict-2a6db2)
![lint: ruff](https://img.shields.io/badge/lint-ruff-d7ff64)
![status: pre-release](https://img.shields.io/badge/status-pre--release-orange)

Odyssean collects postings from public, policy-checked sources, cleans and de-duplicates them, and matches them against your own CV with reasons for each fit and the gaps that remain. It can pre-fill an application form in a visible browser. By default it never submits it; automatic submission is an opt-in setting for your own applications.

There is no hosted service and no Odyssean account. The one thing the maintainer operates is **Westwatch: UK AI/ML Jobs Weekly**, a market snapshot built with `odyssean run --weekly`.

> **Pre-release.** CV matching and assisted apply live on feature branches that are not yet merged to `main`, and their release gates are not passed. See [Project status](#project-status) before relying on any result.

## Contents

[Why Odyssean](#why-odyssean) · [Features](#features) · [Architecture](#architecture) · [Evaluated AI layer](#evaluated-ai-layer) · [Install](#install) · [Quickstart](#quickstart) · [Configuration](#configuration) · [Developer tools (MCP, plugin)](#use-from-developer-tools-mcp-and-claude-code-plugin) · [Privacy and safety](#privacy-and-safety-model) · [Status](#project-status) · [Docs](#documentation) · [Contributing](#contributing)

## Why Odyssean

- **Privacy-first.** Your CV, profile and application history stay in local databases you control. LLM use is optional and off by default. Any model call goes through a consent guard and a redaction gate that fails closed.
- **Human-in-the-loop.** Assisted apply never submits an application. There is no submit command and no code path that clicks, presses Enter or calls `form.submit()`. You read the form and press Submit.
- **Transparent.** Every match carries reasons and gaps quoted from your CV and the posting. Choices about methods, models and thresholds are settled by written experiments (`docs/experiments/`), negative results included.
- **Open data use.** Each connector declares its terms URL, review date, rate limit, attribution and publication policy. Sources whose terms forbid automation are link-out only or excluded.

### Design principle: what Odyssean will not do

- It never submits an application on your behalf.
- It does not automate LinkedIn or Indeed. They are link-out only.
- It has no stealth, proxy rotation, fingerprint handling or CAPTCHA solving. A CAPTCHA or bot wall stops the tool and hands the page back to you. CI runs a denylist guard for stealth and solver tooling.
- It only operates on an allowlist of ATS hosts, and a navigation guard ends the run if a redirect, frame or popup leaves the allowlist.

## Features

| Module | What it does | Status |
|---|---|---|
| **Core engine** (SPEC-001) | Policy-checked ingestion from public ATS endpoints and official data, normalisation, MinHash de-duplication, enrichment (skills, salary to annual GBP, seniority, sponsorship, remote), run reports. SQLite by default, PostgreSQL optional. | Works end to end |
| **Westwatch snapshot** (SPEC-001) | Weekly UK AI/ML market snapshot: email (HTML and text), LinkedIn post text, chart PNGs, source manifest. Aggregates only, cells under 20 suppressed, per-source attribution. | Works end to end |
| **CV and matching** (SPEC-002) | Sandboxed CV parsing (PDF, DOCX), name and contact redaction, BM25 and optional dense retrieval, reranking, explanations and gaps. Runs offline, no torch by default. | Built; M5 gate not passed |
| **Assisted apply** (SPEC-003) | Review pack, per-field approval, pre-fill in a visible browser, hash-chained audit log, application tracking. Off by default. | Built and tested on local mock forms only |
| **Local UI** | FastAPI and htmx app on loopback: CV, profile, matches, privacy, and an approval queue for apply. Strict CSP, CSRF token on every form, Host check, no third-party assets, no telemetry. | Built |

## Architecture

The deterministic pipeline is the production baseline and the only part the weekly snapshot depends on. The AI layer, the agents, the MCP server and the tracing are optional, opt-in and removable: with no LLM provider configured they make zero calls, and the weekly snapshot image installs none of their extras.

```mermaid
flowchart LR
    subgraph Base ["Deterministic pipeline: default, production baseline"]
        ING["Ingest"] --> NRM["Normalise"] --> DDP["Dedup"] --> LCY["Lifecycle"] --> ENR["Enrich: rules"] --> SNP[("Store and Westwatch snapshot")]
    end
    subgraph AI ["AI layer: optional, off by default"]
        ARMS["Matching arms: BM25 default, dense, hybrid, reranker"]
        JDG["LLM judge"]
        EXPL["Explanations"]
        HYB["LLM enrichment hybrid: rules first, LLM only on uncertain fields"]
    end
    subgraph AG ["Agent runtime: opt-in, effects are read or propose only"]
        AGA["Agent A: employer discovery, in progress"]
        AGB["Agent B: weekly analyst draft, in progress"]
        TOOLS["Pipeline tools: allowlisted, results fenced as untrusted"]
        PROP[("Proposal store")]
        APPR{{"Human approval"}}
    end
    subgraph OBS ["Observability: spans and Grafana off by default"]
        LLC["llm_call row per LLM call"]
        SPN["GenAI spans, no content"]
        GRF["Grafana pack on loopback"]
    end
    subgraph EVAL ["Eval harness"]
        LAB["Human labels, one labeller"] --> PRE["Pre-registered EXPs"] --> REP["Record and replay"] --> GATE["CI gate, offline"]
        REP --> RES["RESULTS.md"]
    end
    ENR --> HYB -.-> SNP
    SNP --> ARMS --> JDG --> EXPL
    SNP --> TOOLS
    AGA --> TOOLS
    AGB --> TOOLS
    AGA --> PROP
    AGB --> PROP
    PROP --> APPR
    APPR -->|approved employers, CSV| ING
    SNP --> MCP["MCP server: read-only, three tools, extra mcp"]
    JDG -.-> LLC
    HYB -.-> LLC
    AG -.-> SPN
    LLC --> GRF
    ARMS --> REP
    JDG --> REP
    HYB --> REP
    AG --> REP
```

What runs by default and what does not:

| Part | Default | How to turn it on |
|---|---|---|
| Ingest, normalise, dedup, lifecycle, rule-based enrichment, snapshot | On | `odyssean run` |
| BM25 matching and explanations built from your CV | Off until `ODYSSEAN_FEATURES_CV_MATCHING=true`; no LLM needed | see Match jobs to your CV |
| Dense retrieval, reranker | Off; extras `ml` and `cv` pull torch; models are fetched by name and checksum-verified | `uv sync --extra ml`, `odyssean privacy models fetch MODEL_ID`, `ODYSSEAN_MATCHING_DENSE_ENABLED=true` |
| Similarity search over every stored posting | With CV matching; dense when the model is installed, keyword otherwise | `odyssean match similar "network engineer"` |
| Name model for redaction (needed before any CV text goes to a cloud LLM) | Not installed until you fetch it (1.2 GB) | `odyssean privacy models fetch microsoft/mdeberta-v3-base` then `... fetch urchade/gliner_multi-v2.1` |
| LLM judge, LLM enrichment (hybrid), explanation rewording | Off; needs a provider, a key, consent and a per-run cost cap | `ODYSSEAN_LLM_PROVIDER`, `odyssean llm check` |
| Agent runtime (Agent A, Agent B) | Off; proposals only, nothing is written without your approval | `odyssean agent list`, `agent approve`, `agent reject`; Agent A and Agent B themselves are in progress |
| MCP server | Off; optional extra `mcp`, read-only | `uv run --extra mcp odyssean mcp serve` |
| `llm_call` rows, GenAI spans, Grafana | `llm_call` is always recorded when an LLM is used and holds no content; spans need extra `otel` and an endpoint; content capture is off | [Grafana runbook](docs/runbooks/grafana-monitoring.md) |
| Labelling page, eval runs | Off; `ODYSSEAN_FEATURES_LABELLING=true`; live LLM runs (`eval run`, `agent analyst run`, `agent discover run`) need `--live` and `--approve-usd` covering the printed estimate; `agent discover run --baseline` needs no model | `odyssean eval --help` |
| Eval gate in CI | On for pull requests, replay only, no network and no secrets | `odyssean eval gate` |

Which AI arm, if any, becomes a default is decided by a pre-registered experiment, not by this page. None has been run yet, so none is claimed better than the deterministic baseline.

The matching and assisted-apply flow, unchanged by the AI layer:

```mermaid
flowchart LR
    subgraph Match[CV and matching]
        CV[CV parse and redact] --> M[Match and rank]
        ST[(Store)] --> M --> X[Explain and gaps]
    end
    subgraph Apply[Assisted apply]
        X --> P[Review pack] --> AP{{Your approval}} --> F[Pre-fill in visible browser]
        F --> H{{You click Submit}} --> T[Track]
    end
    LLM[/Optional LLM: consent + redaction gate/] -.-> CV
    LLM -.-> M
    LLM -.-> P
```

## Evaluated AI layer

Every AI stage here has to earn its place against a deterministic baseline, and the method is fixed before any result exists.

- **Human labels.** The maintainer labelled three sets under a written rubric ([rubric-v1](docs/evals/human/rubric.md)): 200 postings (role family, seniority, salary), 100 duplicate-pair judgements and 150 CV-job relevance grades. No value is pre-filled. Labels are committed as ids, hashes and grades only, never posting text. There is one labeller, so every set also records the labeller's agreement with themselves on repeated items.
- **Pre-registration.** Each experiment document states the question, arms, metrics and decision rule before any run. A check fails if the rule changes after results exist.
- **Deterministic baselines.** Rules, BM25 and a rule-based discovery baseline are scored on the same labels as the LLM arms, so an LLM stage is compared with what it would replace.
- **Replay and a cost gate.** LLM answers are recorded once under an approved cost estimate and replayed offline afterwards; CI never calls a provider.
- **Negative results are recorded.** A decision rule that says "keep the default" is a valid outcome and is written up.

### Results (2026-12-18)

All four experiments have run. Each figure below comes from a frozen results file linked from [RESULTS.md](docs/evals/RESULTS.md). Intervals are 95% bootstrap.

| Experiment | Question | Result | Decision |
|---|---|---|---|
| [EXP-019](docs/experiments/EXP-019.md) | Does dense, hybrid or JobBERT retrieval beat BM25? | nDCG@10: BM25 0.804 [0.597, 0.924]; hybrid 0.806 (+0.002, interval includes zero); SBERT 0.740; JobBERT-v2 0.299 (worse). Reranker arms not run (memory). | BM25 stays the default ([ADR-0012](docs/adr/0012-matching-default-bm25-judge-optional.md)) |
| [EXP-020](docs/experiments/EXP-020.md) | Does an LLM beat the enrichment rules? | Accuracy: role family 0.925 vs 0.380, seniority 0.900 vs 0.685, salary 0.977 vs 0.948. Cost $3.07 per 1,000 postings, against a pre-registered limit of $1.00. | Rules stay the default: the LLM passes on accuracy and fails on cost |
| [EXP-021](docs/experiments/EXP-021.md) | Is the LLM relevance judge calibrated to the human grades? | Cohen's kappa 0.395 [0.225, 0.557] against a rule of 0.6; the judge grades +0.43 higher than the human on average. | The judge stays optional and uncalibrated |
| [EXP-022](docs/experiments/EXP-022.md) | Does Pydantic AI beat the hand-written agent loop? | Identical behaviour on the same recorded answers; Pydantic AI adds 10 packages (limit 5) and imports in 2.22 s vs 0.51 s. | Hand-written loop kept ([ADR-0014](docs/adr/0014-agent-runtime-hand-written-loop.md)) |

The LLM arms used `gemini-3.8-flash`. The recorded live runs cost about $1.60 in all at the cap prices, and they replay offline at no cost.

**What the results do and do not show.**
- EXP-019 and EXP-021 rest on 3 queries (one per synthetic persona), so they can rule out only large effects.
- There is one labeller. The repeat agreement of 100% is not blind, because the repeats were labelled in a spreadsheet that showed the same text.
- The clearest finding is EXP-020: the deterministic role-family rules return `other` for most real postings, and an LLM fixes that, but at three times the cost limit set in advance.

Each EXP document states its limits and follow-ups.

| Where | What |
|---|---|
| [SPEC-005](docs/specs/SPEC-005-measured-ai-layer-and-agents.md) | Requirements, decisions and acceptance criteria |
| [PLAN-005](docs/plans/PLAN-005.md) | Task list and phase gates |
| [EXP-019](docs/experiments/EXP-019.md) to [EXP-022](docs/experiments/EXP-022.md) | Pre-registered experiments: retrieval, enrichment, judge calibration, agent runtime |
| [docs/evals/RESULTS.md](docs/evals/RESULTS.md) | Generated results page (`odyssean eval report`) |
| [Write-up draft](docs/writeup/where-agents-beat-rules.md) | Where agents and LLM stages beat rules, where they did not; draft with EXP-019 to EXP-022 results |

### Measured on a live run (2026-12-20)

One end-to-end run with every optional feature switched on, on the maintainer's laptop (Windows 11, 7.7 GB RAM, CPU only, under 1 GB of memory free during the run) with Gemini (`gemini-3.8-flash`) as the provider. These are single measurements on one machine and one CV, not benchmarks: they show that each stage runs and roughly what it costs. Timings on a machine with free memory will be lower.

| Step | Result | Time |
|---|---|---|
| `odyssean llm check` | provider reachable, 34 models listed | 7.5 s |
| `odyssean process` | 9,918 postings normalised, deduplicated (581 merged) and enriched | 259.7 s |
| Role families with IT scope | 3,157 postings moved from `other` to an IT family (software engineer 1,229, technical manager 733, solutions architect 321, backend 199, security 131, systems administrator 107, DevOps/SRE 94, IT support 76, UX/UI 73, and nine smaller ones); the AI/ML families were unchanged for all 9,918 | - |
| `odyssean match run`: filters | 9,337 considered, 1,662 kept (the location filter removed 7,675) | 2.8 to 6.5 s |
| `match run`: BM25 retrieval | status ok | 0.6 to 4.6 s |
| `match run`: dense (all-MiniLM-L6-v2) | status ok; 1,662 postings embedded | 113 to 234 s |
| `match run`: reranker (bge-reranker-v2-m3) | status ok when installed (2.2 GB) | 951 s |
| `match run`: LLM judge | status ok; 15 calls, $0.033 | 116 s |
| `odyssean match similar "network engineer"`: keyword | 9,918 postings searched | 32 s |
| `match similar`: dense, nothing cached | 9,918 postings embedded | 909 s |
| `odyssean privacy models fetch` | reranker 2.2 GB in 272 s; name model 1.16 GB in 144 s; tokenizer in 17 s; all verified against pinned SHA-256 | - |
| `odyssean metrics cv-parse` | field accuracy 0.933 / 0.947 / 0.947 / 0.775 / 0.647 on the original and four held-out sets | - |
| `odyssean apply run` on 8 real Greenhouse-hosted postings, tier 1 | 4 planned and waiting for approval; 4 stopped with "the form requires phone but the profile has no value" | 843 s |
| `apply run` on 4 Ashby and 2 Lever postings, tiers 1 and 2 | 6 handed back: those sites publish no public form schema, so they need tier 3 (a browser you watch) | 14 to 16 s |

What the run found and fixed:

- **The LLM stages had never run on a CV.** The redaction gate refused every call (`model_missing`) because no name model was pinned. One is now pinned and installable; the judge then ran for the first time.
- **A house number survived redaction** next to a street the model had marked, and the gate refused the prompt. The number is now redacted with the street.
- **No Greenhouse posting could be planned.** All 4,862 are stored with the posting page as their link and no separate apply link, and the apply service only read the apply link. It now falls back to the posting link (the allowlist still applies). The mock-form tests had not covered this.
- **Dense search embedded every posting on every run.** Posting vectors are now kept on disk.
- **CI on `main` was red**: the type check over the tests failed, so the SPEC-006 tests had not run there. Fixed; all jobs pass on the three platforms.

What was not measured, and why:

- **No application was submitted.** Planning stops at "awaiting approval". Automatic submission is covered by the mock-form tests only.
- **Tier 3 (the browser tier) was not run against a real site.** It needs a person at the keyboard for any sign-in or CAPTCHA page, and it is handed to you by design.
- **The speed-up from the two caches was not measured.** The second apply run (name model kept in memory) and the second dense search (vectors read from disk) were both stopped by the machine's low-memory guard before they finished. The unit tests show that nothing is loaded or embedded twice; the time saved on real data is not known.
- **The reranker and the LLM judge were not run in the same pass**: the laptop's disk could not hold both models at once.
- **The quality of the LLM judge is not established by this run**: [EXP-021](docs/experiments/EXP-021.md) measured kappa 0.395 against a rule of 0.6, which is why it stays off by default.

## Install

You need [uv](https://docs.astral.sh/uv/) and Python 3.12. There is no packaged release yet; you install from a clone.

```bash
git clone https://github.com/Viraj97-SL/odyssean.git
cd odyssean
uv sync                      # base install: no torch, no browser, no LLM client
```

Add only the extras you need:

| Extra | Adds | Weight |
|---|---|---|
| `postgres` | PostgreSQL driver (`pg8000`) | light |
| `ui` | FastAPI, uvicorn, jinja2, python-multipart | light |
| `apply` | Playwright (then `uv run playwright install chromium`) | light, plus a browser download |
| `llm-gemini` | `google-genai` client | light |
| `retrieval-lite` | `bm25s`: the BM25 retrieval baseline (EXP-019); also part of `ml` | no torch |
| `cv-ml-lite` | scikit-learn, CRFsuite, spaCy: opt-in CV parsing hooks (EXP-018) | no torch |
| `cv` | pdfplumber, python-docx, Presidio, GLiNER | **pulls torch** |
| `ml` | sentence-transformers, bm25s | **pulls torch** |
| `apply-langgraph` | Optional LangGraph apply flow (ADR-0005); not the default | adds ~15 packages |

```bash
uv sync --extra ui --extra apply            # a light, useful combination
```

> **Do not install every extra.** `cv` and `ml` pull torch and large model dependencies. Install them deliberately (`uv sync --extra cv --extra ml`) if you want name-model redaction, dense retrieval and the reranker.
>
> **Docling** (the optional CV layout fallback) is not an extra. It runs in its own isolated uv project, `tools/docling-env`, called through the sandbox subprocess interface ([ADR-0007](docs/adr/0007-docling-isolated-environment.md)). A missing Docling environment is reported as a degraded stage, not hidden.

## Quickstart

No API keys are needed for the default sources.

```bash
cp .env.example .env                  # every setting is documented in the file
uv run odyssean db migrate            # create the SQLite database under data/local
uv run odyssean employers seed        # load the bundled starter list of public job boards
uv run odyssean sources list          # tiers, what is enabled, terms-review age, rate limits
uv run odyssean run                   # fetch, clean, de-duplicate and enrich
uv run odyssean report last           # what the last run did, source by source
```

### Weekly snapshot (Westwatch)

```bash
uv run odyssean snapshot build              # last complete ISO week -> data/local/snapshots/<week>/
uv run odyssean snapshot send               # dry run: shows what would be sent
uv run odyssean snapshot send --confirm     # sends (needs ODYSSEAN_EMAIL_* in .env)
uv run odyssean run --weekly                # run and build in one go; add --confirm to send
docker compose -f docker-compose.example.yml run --rm weekly   # slim non-root image, runs once and exits
```

The build refuses to write anything (exit 3) when a source is not eligible for publication, no section clears the cell rule, or the validation gate fails. Figures from fewer than 20 postings are suppressed. See [docs/runbooks/weekly-run.md](docs/runbooks/weekly-run.md).

![Sample snapshot: headline figures](docs/assets/sample-snapshot/charts/headline_portrait.png)

The chart is generated from synthetic postings (`uv run python scripts/build_sample_snapshot.py`), not real job data.

### Match jobs to your CV

CV matching, the `profile`, `privacy` and `ui` commands are hidden until you set `ODYSSEAN_FEATURES_CV_MATCHING=true`. It runs offline, and what it stores goes into its own database (`data/local/cv/cv_store.db`), never the jobs database the snapshot reads. It is for your own job search, not for screening other people's CVs.

```bash
uv sync --extra cv                              # CV reading (pulls torch via GLiNER; see Install)
uv run odyssean cv add my-cv.pdf                # validate, extract in a sandbox, parse; shows what was found and dropped
uv run odyssean cv show                         # the parsed profile (local only)
uv run odyssean profile prefs set --location London --work-model hybrid --salary-floor 60000
uv run odyssean match run                       # rank stored jobs; each stage reports ok or degraded
uv run odyssean match explain JOB_ID            # matched skills, fit, and gaps, each with quoted text
uv run odyssean cv delete --verify              # remove the CV and everything derived from it
uv run odyssean ui                              # local UI at http://127.0.0.1:8765 (needs --extra ui)
```

A gap is worded "not evidenced in your CV", never "you lack". Ranking sees a redacted view of your profile (no name, contact details, pronouns, photo, address, nationality or graduation year), and a CI name-swap probe must show a score difference of exactly zero. A claim whose quotes do not resolve is dropped before display.

### Assisted apply

```bash
# in .env: ODYSSEAN_FEATURES_ASSISTED_APPLY=true
uv sync --extra apply && uv run playwright install chromium
uv run odyssean apply doctor                        # versions only; installs nothing
uv run odyssean apply plan <job_id>                 # dry run: review pack, no browser
uv run odyssean apply approve <application_id>      # optionally --edit FIELD=VALUE, --reject FIELD
uv run odyssean apply open <application_id> --fill  # visible browser, approved values only; you press Submit
uv run odyssean apply audit <application_id> verify # check the hash chain
uv run odyssean apply abandon <application_id>
```

**The same flow in the UI.** Every step above can also be done in the local UI (`odyssean ui`), so you can stay on one surface ([SPEC-006](docs/specs/SPEC-006-apply-orchestration-and-it-roles.md)):

| Step | Terminal | UI |
|---|---|---|
| Accept the responsible-use notice (once) | `odyssean apply ack` | Applications, which shows the notice first |
| Plan | `apply plan <job_id>` | "Plan application" on a match or a job page |
| Review, type your own value, reject a value, approve | `apply approve <id> [--edit F=V] [--reject F]` | the application's review page |
| Open and fill | `apply open <id> --fill` | "Open the form and fill it"; close the browser window when you are done |
| Record that you sent it, and what happened | `apply mark-submitted <id>`, `apply outcome <id> <result>` | buttons on the same page |

Both surfaces call the same service functions; a test fails if a UI action has no matching command.

- Off by default. A responsible-use notice must be accepted once, in the terminal (`apply ack`, or the prompt on your first interactive `apply` command) or in the UI.
- Allowlisted hosts only: Greenhouse, Lever and Ashby application pages, matched by exact host.
- Low volume: one application at a time, a daily cap (default 5) and a per-employer cooldown (default 7 days), set in the config file only, not by flags.
- Sensitive questions (right to work, sponsorship, criminal record, disability, demographics, salary and similar) are never answered by a model. Free-text drafts need a configured provider and consent, and must cite your profile.
- `plan` works for Greenhouse postings; Lever and Ashby have no public form API, so `plan` stops and shows the link.
- An application is `confirmed` only when a recognised confirmation page is seen after you submit; otherwise it stays `submit_unconfirmed` until you run `apply mark-submitted`, recorded as `user_attested`.
- Tracking: `apply list --funnel`, `apply status`, `apply outcome`.

**Supervised runs: three tiers.** `odyssean apply run JOB_ID... [--max-tier 1|2|3]` (or "Runs" on the Applications page) hands a list of jobs to a supervisor. It plans the run, gives each job to the lowest tier, reads what the tier reports, and moves the job up a tier when a stronger one could manage. It ends with one line per job saying what is left for you.

| Tier | What it does | When it is used |
|---|---|---|
| 1. Scripts | Reads the site's public form description and maps fields with fixed rules. No model, no browser. | First, for every job |
| 2. LLM mapping | Asks your configured model which profile field each remaining question matches. The model sees question labels and profile field names only; values always come from your profile. Needs a provider and your consent. | When tier 1 cannot map enough required fields |
| 3. Browser | Opens the apply page in a visible browser and reads the form from the page itself. Covers Lever and Ashby, which publish no form description. | When there is nothing for tiers 1 and 2 to read |

- Every tier ends with a plan waiting for your approval; filling is the same step as before.
- The tiers, the analyser that decides what follows a failure, and the supervisor share a whiteboard: an ordered log of every delegation, report and decision. Read it with `apply run-show RUN_ID` or on the run's page. `apply runs` lists runs.
- Memory has three layers in your local store: short (one run), medium (30 days, for example what failed for a job) and long (kept). `odyssean match similar "QUERY"` searches every stored posting for the ones most like a phrase. Redis is not built.
- A CAPTCHA, bot check or sign-in page is never worked around. The browser stays open, you are told what to do, and the tool waits for you (five minutes by default). If you do not clear it, the job is reported as needing you. If you saved a sign-in for that site (`odyssean apply signin HOST`, kept in your operating system's keyring and nowhere else; `--check` and `--forget` to inspect or remove it) it is typed in for you; you press the sign-in button and handle any second factor.
- Tier 3 has only been tested against stand-in pages, not a real Lever or Ashby page.

**Automatic modes (opt-in).** Two settings in the `[apply]` table of `odyssean.toml`, both `manual` by default. They are read from that file only, so no environment variable or flag can switch them on.

```toml
[apply]
approval_mode = "auto"   # approve a plan that has nothing left for you to answer
submit_mode = "auto"     # press the form's submit control once, after an approved plan is fully filled
```

- You are responsible for applications sent this way. Each mode needs the notice accepted and is written to the audit log when switched.
- Automatic submission never happens when: a CAPTCHA or other challenge is on the page, a sensitive question is unanswered or would need a model's answer, a required field is empty, an approved value is not on the page as typed, a cap or the minimum gap between submissions (60 seconds by default) is reached, the host is not allowlisted, or the site is LinkedIn or Indeed.
- The click is made once and never repeated. The application is `confirmed` only if a confirmation page is seen; otherwise `submit_unconfirmed`.
- Tested against the local mock forms only, never against a real employer's form.

### Use from developer tools (MCP and Claude Code plugin)

`odyssean mcp serve` exposes your local job database to any MCP client through three read-only tools: `search_jobs`, `market_stats` and `source_status`. It runs over stdio by default, or Streamable HTTP on loopback with `--http`. It opens the database read-only, takes no URLs, writes nothing and reads no CV data.

```bash
# Claude Code, from a checkout
claude mcp add --scope user --env ODYSSEAN_DATA_DIR=/absolute/path/to/data --transport stdio odyssean \
  -- uv run --directory /absolute/path/to/odyssean --extra mcp odyssean mcp serve

# Claude Code, without a checkout
claude mcp add --scope user --env ODYSSEAN_DATA_DIR=/absolute/path/to/data --transport stdio odyssean \
  -- uvx --from "odyssean[mcp] @ git+https://github.com/Viraj97-SL/odyssean" odyssean mcp serve
```

`ODYSSEAN_DATA_DIR` is the folder that holds `odyssean.db`. Configs for Claude Desktop, Cursor and VS Code are in [docs/integrations/mcp.md](docs/integrations/mcp.md).

**Claude Code plugin.** The repo is also a plugin marketplace. The plugin registers the MCP server and adds three skills: `uk-ai-job-market` (answer hiring questions from your data), `odyssean-pipeline` (set up and run the pipeline) and `odyssean-evals` (the pre-registered evaluation workflow; it never fabricates labels).

```text
/plugin marketplace add Viraj97-SL/odyssean
/plugin install odyssean@odyssean-plugins
```

The plugin asks for your data directory when it is enabled. See [docs/integrations/claude-plugin.md](docs/integrations/claude-plugin.md).

## Configuration

Settings come from environment variables with the `ODYSSEAN_` prefix (pydantic-settings), read from `.env`. [`.env.example`](.env.example) lists every setting and is checked by a test.

| Variable | Default | Purpose |
|---|---|---|
| `ODYSSEAN_DATA_DIR` | `data/local` | SQLite database, raw payloads, outputs |
| `ODYSSEAN_DATABASE_URL` | unset (SQLite) | PostgreSQL URL; needs the `postgres` extra |
| `ODYSSEAN_ROLE_SCOPE` | `it` | `it` searches Adzuna, Reed and DWP for all IT roles and offers every role family in the Matches filter; `ai_ml` keeps the AI/ML searches only. `it` uses half of Adzuna's daily quota |
| `ODYSSEAN_SNAPSHOT_ROLE_SCOPE` | `ai_ml` | Scope and wording of the weekly snapshot; `it` words it "UK IT and AI/ML" and breaks out the IT families |
| `ODYSSEAN_LLM_PROVIDER` | `none` | `none`, `gemini` or `openai`. `none` means zero calls |
| `ODYSSEAN_LLM_API_KEY` | unset | Key for the chosen provider |
| `ODYSSEAN_LLM_MODEL` | unset | Model id (no default, so no stale name ships) |
| `ODYSSEAN_LLM_BASE_URL` | unset | OpenAI-compatible endpoint, for example a local server |
| `ODYSSEAN_LLM_MAX_COST_USD_PER_RUN` / `_MAX_CALLS_PER_RUN` | `1.0` / `100` | Per-run cost and call caps |
| `ODYSSEAN_FEATURES_CV_MATCHING` | `false` | Enables CV, profile, match, privacy and ui commands |
| `ODYSSEAN_FEATURES_ASSISTED_APPLY` | `false` | Enables assisted apply |
| `ODYSSEAN_PRIVACY_CLOUD_<PROVIDER>_ALLOW_REDACTED_CV_TEXT` | `false` | Per-provider flag; also needs recorded consent |
| `ODYSSEAN_PRIVACY_LOCAL_LLM_DECLARED` | `false` | Declare that the base URL is a loopback model |
| `ODYSSEAN_SNAPSHOT_USE` | unset | `noncommercial` admits non-commercial-licensed sources into a snapshot; unset fails closed |
| `ODYSSEAN_SNAPSHOT_MIN_CELL` | `20` | Small-cell suppression threshold |
| `ODYSSEAN_UI_HOST` / `_PORT` | `127.0.0.1` / `8765` | UI bind; non-loopback needs an explicit flag |
| `ODYSSEAN_EMAIL_DRY_RUN` | `true` | Snapshot email is built, not sent, until `false` |

Keyed sources (Adzuna, Reed) stay off until you add your own key and enable them. Optional LLM stages (CV field proposer, match judge, explanation rewording) each have their own switch.

## Privacy and safety model

- **Local by default.** The CV is parsed and stored on your machine in an owner-only database. Nothing leaves it except job-source requests.
- **Optional LLM, off by default.** With a cloud provider, redacted CV text is sent only if the provider's flag is true **and** you have recorded consent (`odyssean privacy consent <provider>`, which shows exactly what is and is not sent). Without consent, the run exits with code 3 and sends nothing. `odyssean privacy preview` shows the exact payload; `privacy revoke <provider>` withdraws consent.
- **Redaction fails closed.** Without a name model installed, a cloud call is refused and the stage reports `degraded`. Without a model, names are redacted by patterns only (`cv redact-preview` says so). The name model is pinned by revision and checksum and is installed only when you ask: `odyssean privacy models fetch microsoft/mdeberta-v3-base` then `odyssean privacy models fetch urchade/gliner_multi-v2.1` (about 1.2 GB). Nothing downloads a model at run time. After redaction the gate still scans for your own name, email, phone, address and postcode and refuses the call if any is left.
- **Constrained model output.** Answers must fit a schema, every field a proposer adds must be quoted from your CV, and a rewording may not add a fact.
- **Apply cannot submit.** Enforced by an action guard, a navigation guard, an exact-host allowlist, and CI proofs (static and end-to-end) that no POST happens before the human submits.
- **Cleanup.** `odyssean cv delete --verify` removes the file, profile, redacted text, embeddings, results and cached scores, and lists what remains. Consent records and audit counters hold no CV content and stay.
- **Posting hygiene.** Recruiter names, emails and phone numbers are stripped at ingestion.
- **UI.** Loopback only, Host header check, CSRF on every form, CSP `default-src 'none'` with scripts and styles from self only, no third-party assets, no telemetry. It has no login, so a non-loopback bind needs `--i-understand-no-auth`.

Full analysis: [THREAT_MODEL](docs/THREAT_MODEL.md), [SECURITY.md](SECURITY.md).

### Exit codes

| Code | Meaning |
|---|---|
| `0` | Success |
| `1` | Hard failure: a stage or source failed, the database is not ready, a send failed |
| `2` | Usage error (bad arguments) |
| `3` | Policy refusal, nothing published or sent: ineligible source, validation gate, missing consent, apply refused (feature off, no approval, cap, host off the allowlist) |

## Data sources and responsible use

| Tier | Sources | Default |
|---|---|---|
| Default-on | Greenhouse, Lever, Ashby, SmartRecruiters, Workable and Personio public endpoints; UK Home Office sponsor register; Hacker News "Who's Hiring" (contact details stripped); DWP Work Hub; ESCO, O*NET, ONS | On |
| Opt-in | Adzuna, Reed, Companies House, The Muse, JobSpy, Tavily and SerpAPI proxies, Workday, Recruitee, Teamtailor RSS, Lightcast | Off until you enable with your own key or consent |
| Link-out only | LinkedIn, Indeed, Wellfound | Never fetched or automated |
| Not supported | Sources whose terms forbid this use, proxy rotation, CAPTCHA bypass, anti-detect browsers | Excluded |

You are responsible for each site's terms, robots.txt and rate limits, and for the data-protection law that applies to you. Odyssean is not legal advice and has no affiliation with any source or employer. Sources marked `aggregate_noncommercial` (for example Adzuna and Reed) appear in a snapshot only if you set `ODYSSEAN_SNAPSHOT_USE=noncommercial`; if you earn revenue from what you publish, do not. See [docs/runbooks/tos-review.md](docs/runbooks/tos-review.md).

## Project status

**Active development ended on 2026-12-21.** The repository stays public under Apache-2.0 and can be cloned, run and forked as it is; the open items below are not scheduled. The weekly snapshot job is the only thing the maintainer runs.

**Pre-release (version 0.0.1).** There is no packaged release. SPEC-001 to SPEC-005 are all on `main`.

- **Core engine and Westwatch (SPEC-001):** approved and working end to end.
- **CV and matching (SPEC-002, M5):** implemented; the gate is not passed. all-MiniLM-L6-v2 and JobBERT-v2 are now pinned by checksum, and EXP-019 has measured the retrieval arms on human labels. The reranker and the name-redaction model are pinned too, and the reranker and the LLM judge have each run once on real data (see "Measured on a live run"). Pending: the silver-labelled evaluation runs and the nDCG target. See [M5_GATE](docs/M5_GATE.md).
- **Assisted apply (SPEC-003, M6):** implemented and tested against local mock forms. On real data it has been run as far as planning: 4 of 8 real Greenhouse postings planned through to "awaiting approval" (2026-12-20). Opening a real form in the browser and a person clicking Submit has not been done; that check is a maintainer step ([runbook](docs/runbooks/apply-real-site.md)), as are the other items in [M6_GATE](docs/M6_GATE.md).

- **Apply orchestration and IT roles ([SPEC-006](docs/specs/SPEC-006-apply-orchestration-and-it-roles.md)):** on `main`. Built: the whole apply flow in the UI or the terminal; IT role families beyond AI/ML (software, front end, back end, mobile, DevOps/SRE, cloud, network, security, QA, IT support, systems and database administration, architecture, technical management, UX/UI) with `ODYSSEAN_ROLE_SCOPE=it` to search for them; supervised runs over three tiers with a shared whiteboard and three memory layers; opt-in automatic approval and submission. Tested with mock forms and stand-in pages only, not against a real employer's site. Similarity search over stored postings is built (`odyssean match similar`). Not built: Redis, and resuming the same application after a challenge. The design excludes defeating CAPTCHAs or bot detection: a challenge is handed to you.

**Known limitation: the rule-based CV parser does not generalise well to unseen layouts.** It now covers ten UK layouts (reverse-chronological, skills-based, graduate, academic, flattened two-column, personal statement first, contractor, career change, NHS / public sector, skills matrix) and UK headings, dates, qualifications, postcodes and phone forms, each with a synthetic fixture. On held-out data field accuracy still ranges from 0.65 to 0.95 depending on the split (the weakest split was 0.39 before the UK rules, and is no longer independent because its failure causes were known when the rules were written); two designer-style layouts stay at about 0.22, and pattern-only name recall can be low, so a name may survive redaction on a real CV (see [EXP-009](docs/experiments/EXP-009.md) and [EXP-018](docs/experiments/EXP-018.md)). Review the parsed profile with `odyssean cv show` and correct it. The CV-parsing eval sets are silver (labelled by two LLMs, adjudicated by a third) plus small synthetic subsets, so those numbers show regressions, not how well it will work on your CV. The retrieval, enrichment and judge results above use the maintainer's human labels.

**Roadmap** ([ROADMAP](docs/ROADMAP.md)): M5 gate close-out, M6 real-site check, then M7 (v1.0: docs site, demo, contributor guide, release), preceded by a deferred legal review.

## Documentation

| Where | What |
|---|---|
| [docs/ROADMAP.md](docs/ROADMAP.md) | Stage map, milestones, source policy |
| [docs/specs/](docs/specs) | SPEC-001 (core engine and snapshot), SPEC-002 (CV and matching), SPEC-003 (assisted apply), SPEC-004 (data and observability), SPEC-005 (measured AI layer and agents) |
| [docs/plans/](docs/plans) | PLAN-001, PLAN-002, PLAN-003 and PLAN-005 |
| [docs/adr/](docs/adr) | Decisions, including ADR-0005 (apply orchestration) and ADR-0007 (Docling isolation) |
| [docs/experiments/](docs/experiments) | EXP-xxx write-ups, including negative results |
| [docs/evals/](docs/evals/README.md) | Golden sets and thresholds |
| [docs/M5_GATE.md](docs/M5_GATE.md), [docs/M6_GATE.md](docs/M6_GATE.md) | Release gate checklists |
| [docs/runbooks/](docs/runbooks) | Weekly run, terms review, real-site apply check |
| [docs/integrations/](docs/integrations/mcp.md) | MCP client setup and the Claude Code plugin |
| [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md), [docs/TEST_STRATEGY.md](docs/TEST_STRATEGY.md) | Security and test approach |
| [CHANGELOG.md](CHANGELOG.md), [docs/LEARNINGS.md](docs/LEARNINGS.md) | History and lessons |

## Contributing

There is no separate CONTRIBUTING.md yet; the contributor guide is part of the v1.0 milestone. Until then, read [CLAUDE.md](CLAUDE.md) for the project rules, Definition of Done and coding standards. In short:

1. Specify first: a spec in `docs/specs/` with testable acceptance criteria, a plan, and an ADR for significant decisions.
2. Implement one task at a time, test first.
3. Show lint, type-check, test and security-scan output before claiming a check passes (`ruff`, strict `mypy`, `pytest` with an 80% coverage floor).
4. Decide methods, models, sources and thresholds by experiment, and write up negative results.
5. Use Conventional Commits and reference the spec ID. Update the CHANGELOG, README and spec status.

To run the PostgreSQL storage tests locally, point `ODYSSEAN_TEST_POSTGRES_URL` at a scratch database. Report security issues as described in [SECURITY.md](SECURITY.md).

## License

Apache License 2.0. See [LICENSE](LICENSE).

## Acknowledgements

Odyssean builds on [ats-scrapers](https://pypi.org/project/ats-scrapers/) for ATS access, [ESCO](https://esco.ec.europa.eu/) and [O*NET](https://www.onetcenter.org/) taxonomies, the UK Home Office sponsor register and ONS statistics (attributed per source in each snapshot), and the open-source libraries it depends on: SQLAlchemy, Typer, pydantic, FastAPI, htmx, Playwright, Presidio, GLiNER, sentence-transformers, bm25s and datasketch. The project is named after the swift huntress of Greek myth. Maintained by [Viraj97-SL](https://github.com/Viraj97-SL).
