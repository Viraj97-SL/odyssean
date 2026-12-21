# Roadmap

Status: Draft v2 (post-research), 2026-12-12. Evidence summary: [R-00 synthesis](research/R-00-synthesis.md) (inputs R-01..R-04).

## Product shape
- **Self-hosted, open-source toolkit** (Apache-2.0). Anyone clones/forks and runs it locally or on their own infra.
- **Not a hosted service.** The maintainer operates exactly one thing: the **weekly UK/London AI/ML job-market snapshot** (email + LinkedIn-ready charts).
- User flow: discover → acquire → store → upload your CV → see matches with explanations and gaps → assisted apply (form pre-filled in a visible browser; the user clicks Submit themselves).
- Carried over from JobForge v0.x (private repo): connectors, dedup, analytics, prescreen, reporting. **Not carried over:** personal CVs, skill inventory, project bank, git history. CV tailoring is off by default behind a feature flag.

### Maintainer decisions (2026-12-12)
- **D1** Snapshot is non-commercial: all sources, aggregate only, per-source attribution; `publication` policy per connector and `snapshot.use: noncommercial` gate (ADR-0002).
- **D2** CV privacy: local by default; cloud LLM gets only redacted CV text after explicit opt-in (config flag plus first-use consent).
- **D3** ATS connectors via `ats-scrapers` behind our `Connector` interface (ADR-0003).
- **D4** Golden sets are silver (AI-labelled): two LLM labellers, a third adjudicates, kappa and PABAK reported, plus a small synthetic sanity subset with known truth. No human adjudication. *Superseded for SPEC-005 sets (2026-12-14): human labels are ground truth; silver labels may exist but are never ground truth ([SPEC-005](specs/SPEC-005-measured-ai-layer-and-agents.md)).*
- **D5** ADR-0001 accepted, SPEC-001 approved; legal review deferred to before M7; seed lists included as opt-in with licence notes.

### Source policy (from R-03)
- **Default-on:** public ATS endpoints (Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Personio), Home Office sponsor register, HN Who's Hiring (PII stripped), DWP Work Hub (low rate, personal use), ESCO and O*NET (attributed), ONS statistics.
- **Opt-in (own key or explicit enable):** Adzuna, Reed, Companies House, The Muse, JobSpy, Tavily/SerpAPI search-proxy connectors (LinkedIn/Indeed/Wellfound link-out only), Workday cxs, Recruitee, Teamtailor RSS, Lightcast.
- **Avoid:** Jooble, Careerjet, direct LinkedIn/Indeed scraping or automation, proxy rotation, CAPTCHA bypass, anti-detect browsers.

## First-principles stage map
Each stage has an owner metric and a baseline measured on the v0.x code in M1, so every later change can be shown to help.

| # | Stage | Ground-level question | Primary metric(s) |
|---|---|---|---|
| 1 | Discover | Which employers and boards post UK AI/ML jobs? | Source coverage vs a labelled sample of real postings |
| 2 | Acquire | How do we fetch each posting reliably, legally, cheaply? | Fetch success %, freshness lag (h), cost / 1k jobs |
| 3 | Normalise | What is a "job" (canonical schema)? | Schema-valid %, field completeness % |
| 4 | Dedup / entity resolution | When are two postings the same job / company? | Pairwise precision / recall, cluster purity |
| 5 | Enrich | Skills, seniority, salary, sponsorship, remote, role family | F1 / accuracy vs golden set |
| 6 | Store and index | Raw → clean → curated; full-text + vector | Reprocess time, query p95 |
| 7 | CV parse | PDF/DOCX → structured profile (+ PII redaction) | Field F1 on synthetic CVs, redaction recall |
| 8 | Match and rank | Which jobs fit this person? | nDCG@10, P@10 on labelled CV–job pairs |
| 9 | Explain and gaps | Why it matches, what's missing | Faithfulness (calibrated LLM judge, checked on a synthetic sanity subset) |
| 10 | Assisted apply | Understand the form, draft grounded answers, submit on approval | Field-mapping accuracy, answer groundedness, approval rate |
| 11 | Track | What happened after applying? | Funnel conversion (user-recorded) |
| 12 | Market intelligence | What is the UK AI/ML market doing this week? | Week-over-week stability, reproducibility, source-mix bias |

## Milestones
| M | Name | Outcome | Gate |
|---|---|---|---|
| M0 | Foundation | Kit, CI (ruff/mypy/pytest/pip-audit/gitleaks), src layout, config, provider-agnostic LLM interface, synthetic fixtures | SPEC-001 approved |
| M1 | Research and baseline | R-01..R-04 reviewed; silver golden sets v0; v0.x pipeline measured on every stage metric | Baseline report |
| M2 | Ingestion v2 | Broad AI/ML role taxonomy, ATS public feeds, employer discovery, per-source policy, raw/clean/curated storage | EXPs for sources and dedup |
| M3 | Enrichment | Skills taxonomy, salary, seniority, sponsorship, remote; chosen by experiment | EXPs + ADR |
| M4 | Weekly market snapshot v2 | Replaces the maintainer's Railway email; LinkedIn-ready charts, methodology note | Two consecutive clean weekly runs |
| M5 | CV and matching | CV upload, parse, redact, hybrid retrieval + rerank, explanations, gaps, local UI. Spec: [SPEC-002](specs/SPEC-002-cv-and-matching.md) (Approved). **Status (2026-12-13): implemented and documented; gate not passed.** Update 2026-12-20: all models pinned; the reranker and the LLM judge each ran once on real data. Still pending: silver labels and EXP-010 to EXP-012: [M5_GATE.md](M5_GATE.md) | nDCG target met |
| M6 | Assisted apply | Greenhouse/Lever/Ashby form filling, grounded answers, approval queue, dry-run default, audit log. Spec: [SPEC-003](specs/SPEC-003-assisted-apply.md) (Approved). Status 2026-12-13: built and tested on local mock forms; docs done; update 2026-12-20: SPEC-006 added the whole flow in the UI, supervised runs over three tiers, opt-in automatic modes and IT roles, and real Greenhouse postings plan through to approval; the real-site browser check is still pending, see [M6 gate checklist](M6_GATE.md) | Red-team + eval pass |
| M7 | v1.0 launch | Docs site, demo, contributor guide, release, LinkedIn launch post | DoD + threat model review |

**Active development ended on 2026-12-21.** M7 (docs site, demo, packaged release) and the deferred legal review are not scheduled. What is open when the work stopped: the M5 items above, the M6 real-site browser check, Redis for the memory layers, resuming an application after a challenge, and a background job for runs started in the UI.
| M8 | Evaluated AI layer and agents | Human-labelled eval sets, pre-registered experiments EXP-019 to EXP-023, GenAI observability, two bounded agents and a read-only MCP server, CI gate on frozen AI metrics. Spec: [SPEC-005](specs/SPEC-005-measured-ai-layer-and-agents.md) (Approved); plan: [PLAN-005](plans/PLAN-005.md) | Each phase gate in `docs/AI_LAYER_GATE.md` (planned) |

The maintainer's existing Railway job keeps running from the v0.x repo until M4 replaces it.

## Top risks
1. **Blocking or ToS breach at sources.** Prefer official APIs and public ATS feeds; per-source policy; risky connectors off by default; caching.
2. **Misuse of assisted apply.** Per-submission approval, rate limits, no LinkedIn/Indeed automation, clear responsible-use docs.
3. **Personal data leakage.** No real data in the repo; redaction before LLM calls; gitleaks; synthetic fixtures.
4. **Scope creep across a long project.** Gated milestones; M4 delivers visible value early.
5. **LLM cost and vendor lock-in.** Provider-agnostic interface, local-model option, per-run cost caps, prescreen before LLM.
