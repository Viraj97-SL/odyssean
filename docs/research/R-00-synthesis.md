# R-00: Research Synthesis (R-01..R-04)

- **Date:** 2026-12-12
- **Inputs:** [R-01 commercial landscape](R-01-commercial-landscape.md), [R-02 open-source landscape](R-02-open-source-landscape.md), [R-03 data sources and legal](R-03-data-sources-and-legal.md), [R-04 methods and evaluation](R-04-methods-and-evaluation.md)
- **Citation style:** `R-0x [n]` means source number n in that report's Sources list. `R-0x §` means a section of that report. Nothing here is new research; every claim traces to those four reports.
- **Overall confidence:** MEDIUM, inherited from the inputs. Employer-side data and ATS endpoint docs are strong. Pricing, star counts, vendor benchmarks and many 2026 preprints are weak (see "Contradictions and weak evidence").

---

## Executive summary

1. **Source backbone.** Public ATS job-board endpoints (Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Personio) are documented, unauthenticated and the lowest-risk way to acquire jobs (R-03 [S11][S12][S13]). Board scraping decays; JobFunnel was archived for that reason (R-02 §Lessons 1).
2. **Assisted apply has one legitimate shape.** No third-party submit API exists without the employer's key (R-03 §3). The product is therefore a pre-filled form in a visible browser with the user clicking Submit. R-01 and R-02 agree that the market is moving to human-in-the-loop, and employers are punishing volume (R-01 [11][12][13]).
3. **Deterministic first, LLM as fallback** for form mapping, salary, dedup and matching. This is the common thread in R-02 (ai-job-pilot, FormFilla) and R-04 (all five stages).
4. **The weekly snapshot is where the legal risk concentrates.** Publishing aggregates is fine in principle, but Adzuna and DWP terms restrict commercial or published use (R-03 [S1][S6]). Resolved 2026-12-12: the snapshot is declared non-commercial, so all sources are used in aggregate only with per-source attribution, gated by a per-source `publication` policy and a `snapshot.use` setting (ADR-0002). The residual risk (no written provider confirmation, terms can change) is accepted and reviewed quarterly.
5. **Nothing here is validated on Atalanta's own data.** Most method claims come from papers or vendors on other datasets. The evidence supports running experiments, not adopting methods on trust.

---

## What the evidence says

**F1. ATS-first acquisition is stable and permitted; board scraping is not.**
Lever states postings "may be scraped by third parties" (R-03 [S12]); Ashby and Lever return structured compensation and workplace type (R-03 [S12][S13]). JobFunnel was archived and JobSpy's issue tracker shows repeated 403/429 blocks and silent empty descriptions (R-02 §1, §Lessons 1-2). ats-scrapers (MIT) covers many ATSs behind one schema (R-02 §1).

**F2. Third parties cannot submit applications via ATS APIs.**
Greenhouse, Lever and Ashby submit endpoints need the employer's key (R-03 [S11][S12][S14]). So the only route is the public web form, with the user doing the final click (R-03 §3). LinkedIn and Indeed prohibit automation of apply (R-03 [S22][S23]).

**F3. Employers are actively countering automated and volume applications.**
Applications per job rose from 28 to 95 (2021-2025) (R-01 [13]); 89% of UK and Ireland employers think they have rejected real candidates because applications looked fake (R-01 [11]); countermeasures include CLEAR identity checks and AI interviews (R-01 [19][11][12]). No independent controlled study shows mass-apply beating targeted apply (R-01 §Outcomes). Human approval and per-employer caps are the defensible default (R-01 [6][8]).

**F4. Fabrication and runaway automation are the main trust failures of competitors.**
JobCopilot reviews report invented details and continued applying after switch-off (R-01 [10]); Simplify's no-fabrication rule and audit trail are the model to copy (R-01 [8]). R-02 §Lessons 7 reaches the same conclusion across OSS projects.

**F5. Deterministic form mapping works; agent loops are slow and unreliable.**
ai-job-pilot reports 42/42 Greenhouse and 82/82 Ashby+Lever fields with no model calls (R-02 §2, self-reported). AIHawk's agent loop takes 3-27 minutes per form (R-02 [sites.md]). FormFactory reports under 5% end-to-end form accuracy for agents (R-04 [34]). Success should be defined by the confirmation page, not the Submit click (R-02 §Lessons 2).

**F6. Skill linking beats span tagging; dedup needs more than MinHash.**
LLM few-shot span extraction scores 25.0 strict F1 vs 62.6 for a supervised model on SkillSpan (R-04 [3]). Bi-encoder ESCO linking gains +15-25 points RP@5 (R-04 [6][7]). On 176 pairs, text overlap gives F1 0.55 while a skill-centric score gives 0.94 (R-04 [13]). Small sample; needs replication on UK data.

**F7. A cascade (bi-encoder, cross-encoder, LLM top-k) is the industry pattern, but evidence on the savings is mixed.**
LinkedIn distils an LLM judge into smaller rankers (R-04 [24][25]). A vendor benchmark shows LLM listwise at 0.78 vs cross-encoder 0.74 nDCG@10 (R-04 [26], vendor); a 2025 study finds bge-reranker-v2-m3 ahead of an LLM reranker (R-04 [27]). One benchmark found a small LLM judge no better than embeddings and about 850x slower (R-04 [23], snippet only).

**F8. Name bias exists in embedding and LLM ranking and varies by model; UK regulators expect minimisation.**
Wilson & Caliskan found retrievers favour white-associated names (R-04 [29][30]); newer models show smaller gaps (R-04 [31], snippet only). The ICO audit recommends data minimisation (R-04 [32]).

**F9. UK law pushes toward aggregate-only publication and PII stripping.**
Recruiter names and emails in ads are personal data and ICO treats scraping as high-risk (R-03 [S32]). Database right risk concentrates on publishing row-level copies of one board (R-03 §5.3). The s29A TDM exception covers only non-commercial research (R-03 [S31]).

---

## Decisions this drives

| Decision | Evidence | Confidence | Where recorded |
|---|---|---|---|
| ATS public feeds are the default-on acquisition backbone; board scrapers are opt-in | F1; R-03 §2.2, §6 | High | SPEC-001 (connector framework), ADR (source policy) |
| Per-connector metadata (tier, tos_url, tos_reviewed_on, rate_limit, `publication` = aggregate_ok / aggregate_noncommercial / never, attribution); snapshot builder includes `aggregate_noncommercial` sources only when `snapshot.use = noncommercial`, and never includes `never` sources (decision D1) | R-03 §6 "Engineering hooks"; R-03 §5.6 | High | SPEC-001, ADR-0002 |
| Quarterly ToS review of every connector | R-03 §8 (terms change: Recruitee Feb 2027, Indeed 2026) | High | SPEC-001, ADR |
| Avoid Jooble, Careerjet, direct LinkedIn/Indeed automation, proxy rotation, CAPTCHA bypass, anti-detect browsers | R-03 §2.1, §5.6; R-02 §Avoid | High | ADR (source policy) |
| Assisted apply = Playwright pre-fill in a visible browser; user clicks Submit; allowlisted ATS domains; stop at CAPTCHAs | F2; R-03 §3; R-02 §Lessons 5 | High | ROADMAP, SPEC-003 |
| Apply: answers must cite CV evidence, done only on confirmation page, audit log, per-employer cap | F4, F5; R-01 [6][8]; R-02 §Lessons 2, 7 | Medium-High | SPEC-003 |
| Deterministic field mapping first, LLM only for unmapped or free-text fields | F5 | Medium (self-reported results) | EXP (apply mapping), SPEC-003 |
| Playwright (Apache-2.0) as browser layer; no AGPL/GPL dependencies; no CC BY-NC data | R-02 §5, §Avoid | High | ADR (dependencies and licences) |
| Strip recruiter names, emails and phones on ingest; snapshot publishes aggregates only, no descriptions, small cells (n<20) suppressed, with attribution | F9; R-03 §5.4, §6; R-04 §Stage 6 | Medium-High (not legal advice) | SPEC-001 |
| Snapshot uses all sources (ATS feeds, sponsor register, ONS, Adzuna, Reed, DWP Work Hub, HN, opt-in search-proxy connectors) in aggregate only, as a non-commercial publication, with per-source attribution; residual risk recorded and reviewed quarterly (supersedes "ATS + sponsor + ONS only until clarified") | R-03 [S1][S6]; maintainer decision D1, 2026-12-12 | Medium (no written provider confirmation) | SPEC-001, ADR-0002 |
| Bundle ESCO and O*NET with attribution; Lightcast opt-in only | R-03 [S37][S38][S39] | High | ADR (taxonomy) |
| Evaluate dedup as MinHash candidates + normalisation + skill-feature classifier | F6; R-04 §Stage 2 | Medium (n=176 study) | EXP (dedup) |
| Evaluate local ESCO-linking bi-encoder with LLM only for low-confidence cases | F6; R-04 §Stage 1 | Medium | EXP (skills) |
| Evaluate cross-encoder stage before LLM scoring (target at least 50% fewer LLM calls, under 0.02 nDCG@10 loss) | F7; R-04 §Stage 4 | Low-Medium (conflicting evidence) | EXP (matching) |
| Redact names before scoring; run name-swap probes | F8; R-04 §Stage 4 | Medium | SPEC-002, EXP (fairness) |
| Report market stats with intervals, n<20 suppression, fixed-source-weight index, Mann-Kendall trends | R-04 §Stage 6 | Medium | SPEC-001, EXP (snapshot stability) |
| Eval protocol: two different LLMs label independently, a third LLM adjudicates disagreements, no human adjudication (decision D4); sets are called "silver (AI-labelled)"; agreement reported (kappa at least 0.6, PABAK); a small synthetic sanity subset with known ground truth anchors each set; synthetic CVs for parse and fairness only | R-04 §Stage 7, adapted by D4 | Medium-Low (labeller bias is shared across LLMs; agreement is not accuracy) | TEST_STRATEGY, SPEC-001 FR-35 |
| Stack choices (language, storage, orchestration, LLM layer) | Not decided by R-01..R-04; only R-04 baseline describes the current stack | n/a | ADR (Proposed) |
| ATS connectors: adopt `ats-scrapers` 0.4.0 (MIT) behind our own `Connector` interface, pinned, base install only, requests routed through our shared HTTP client; first-party connectors remain the fallback | R-02 §1; verification in ADR-0003 (decision D3) | Medium | ADR-0003 |
| CV privacy: local by default; a cloud LLM receives only redacted CV text, after an explicit config opt-in plus a first-use consent prompt (decision D2) | R-03 §5.4 | Medium-High | THREAT_MODEL T-14, README Privacy, SPEC-002 (later) |

---

## Contradictions and weak evidence

**Anomalous or unverifiable claims**
- **GitHub star growth.** career-ops (88,059 stars, created 2026-04-04) and ai-job-search (75,684, created 2026-03-18) grew far faster than Resume-Matcher (29.6k over years); inflation cannot be ruled out. Stars must not be used as a quality signal (R-02 §2 note).
- **AIHawk history.** README history only goes back to 2026-09-29; the repo briefly hosted a different product ("Dots") before the 2026-11-04 relaunch; it has been renamed several times (R-02 §2). The claim that LinkedIn blocked its author comes from a secondary source (hi-tech.mail.ru); R-01 [18] reports the account restriction from Semafor, R-02 could not corroborate. Treat as partly conflicting.
- **Self-reported results, no execution.** ai-job-pilot's 42/42 fields, AIHawk's nDCG@10 = 0.683 on private data, and freehire's 8.2M postings are maintainer claims (R-02 §Methodology limits).

**Single-source, vendor-run or competitor-sourced**
- Most pricing and many tool reviews in R-01 are competitor-published (LoopCV, Adzuna, Scale.jobs, Jobright, Scoutify) (R-01 header, §Methodology).
- Vendor outcome claims: ApplyIQ 2x shortlisting, Greenhouse "My Dream Job" 5x hire rate, Indeed 38% (R-01 §Outcomes).
- Huntr data (tailored 5.8% vs 3.73%) is self-reported and US/tech-skewed (R-01 [15]).
- Sonara shutdown details are secondary-source only (R-01 [2][3]).
- Benchmark numbers from Datalab/Marker, ZeroEntropy and Skyvern are vendor-run (R-04 §Methodology).
- Several 2026 preprints were cited from snippets or abstracts only: R-04 [21][22][22b][23][31].

**Unverified rate limits and terms**
- Adzuna limits (about 25/min, 250/day), Reed 1,000/day, The Muse 500/3,600 per hour, HN 10k/h are third-party figures (R-03 §2.1).
- Reed, Jooble, Careerjet, The Muse, Greenhouse developer terms and Common Crawl terms were not obtained (R-03 §8).
- Workable unauthenticated endpoints, SmartRecruiters key requirement (conflict), Teamtailor RSS, Workday CXS and Lightcast free-tier limits are unconfirmed (R-02 §1, R-03 §2.2, R-04 gaps).
- Indeed legal page was only partly read; the general scraping clause was not seen (R-03 [S22]).
- The Adzuna vs DWP "non-commercial" question for LinkedIn posts of the snapshot is unresolved (R-03 §6; DWP footer says OGL v3.0 while terms bar commercial use).

**Conflicts between reports or sources**
- LLM vs cross-encoder reranking: vendor says LLM wins on quality (0.78 vs 0.74) while an academic study says bge-reranker-v2-m3 wins (R-04 [26] vs [27]).
- Document parsers: Marker vs Docling ranking flips by benchmark and vendor (R-04 [18]).
- Greenhouse CAPTCHA/velocity-filter claims come from practitioner blogs (R-01 [20]).
- Legal points (CMA scraping, database right, TDM exception status) are non-lawyer summaries; several statements are inference (R-03 header, §5).

**Gaps**
- No independent controlled study of auto-apply outcomes (R-01). No public seniority benchmark, UK job-CV relevance dataset or ATS form benchmark (R-04). Limited UK-specific players researched (R-01).

---

## Experiment backlog

This table is the canonical EXP ID registry; SPEC-001 and ADR-0001 reference these IDs. Each becomes `docs/experiments/EXP-xxx-<slug>.md` when started. Baselines are the v0.x pipeline per ROADMAP M1. Per decision D4, every "labelled" dataset below is silver (AI-labelled) unless it is synthetic with known ground truth, and results are reported "vs silver labels". Stages 6 and 11 have little direct evidence in R-01..R-04; their experiments are engineering checks, not literature-backed.

| EXP id | Stage | Hypothesis | Metric | Dataset | Priority |
|---|---|---|---|---|---|
| EXP-001 | All stages (baseline) | Measure the v0.x pipeline on every stage metric so later changes can be compared (SPEC-001) | All stage metrics in ROADMAP | v0.x code + frozen weekly snapshot of fetched postings | P0 |
| EXP-005 | Cross-cutting (LLM layer) | Structured-output reliability differs enough between providers/models to matter for the LLMClient design (ADR-0001) | Schema-valid rate, field accuracy, cost per 1k calls | Golden enrichment subset | P1 |
| EXP-006 | 1 Discover | Seeding from sponsor register + Companies House + ATS-slug discovery finds more UK AI/ML employers with live ATS boards than a manual watchlist (R-03 §4) | Source coverage vs labelled sample; employers resolved to ATS % | Labelled sample of real UK AI/ML postings; sponsor CSV | P1 |
| EXP-007 | 2 Acquire | Public ATS endpoints give higher fetch success and lower freshness lag than board scrapers (R-02 §Lessons 1) | Fetch success %, freshness lag (h), cost per 1k jobs | Default-on connectors vs opt-in connectors, 2-week run | P0 |
| EXP-008 | 3 Normalise | A canonical schema maps all default-on feeds with at least 95% schema-valid records | Schema-valid %, field completeness % | Saved fixtures from each ATS | P0 |
| EXP-002 | 4 Dedup / entity resolution | MinHash plus a skill-weighted pair classifier raises pair F1 by at least 0.10 without lowering recall (R-04 H2) | Pair P/R/F1, B-cubed F1, unique-count error | 400 labelled candidate pairs | P0 |
| EXP-003 | 5 Enrich | Bi-encoder ESCO linking matches Gemini Flash skill-set F1 at under 5% of the cost (R-04 H1); extract-then-normalise salary and sponsor-register join beat regex and text cues | Skill-set micro-F1, enum macro-F1, salary tuple exact match, MAE (GBP), cost per 1k | 200 labelled UK AI/ML postings (+ SkillSpan sanity check) | P0 |
| EXP-004 | 6 Store and index | Raw/clean/curated layout with FTS plus vectors meets reprocess and query targets on a laptop | Reprocess time, query p95 | v0.x DB plus a 100k-posting synthetic load | P2 |
| EXP-009 | 7 CV parse | PyMuPDF with Docling fallback plus Pydantic schema and source-span check reaches at least 95% field accuracy; Presidio+GLiNER redaction reaches high recall (R-04 H3) | Field accuracy, hallucination and omission rate, PII recall/F2 | 30 synthetic CVs across 5 templates | P1 |
| EXP-010 | 8 Match and rank | Cross-encoder (bge-reranker-v2-m3) before the LLM cuts LLM calls by at least 50% with under 0.02 nDCG@10 loss (R-04 H4a) | nDCG@10, Recall@50, LLM calls and GBP per run | 3 personas x 150 graded postings (synthetic personas) | P0 |
| EXP-011 | 8 Match and rank (fairness) | Name redaction before scoring makes scores invariant to name swaps (R-04 §Stage 4) | Mean abs score delta, rank-flip rate | Synthetic CVs with counterfactual names | P1 |
| EXP-012 | 9 Explain and gaps | Gap lists tied to ESCO IDs are faithful to the CV and posting | Faithfulness (calibrated LLM judge plus human spot-check), kappa at least 0.6 | Subset of EXP-010 pairs | P1 |
| EXP-013 | 10 Assisted apply | Deterministic mapping plus LLM fallback reaches at least 95% correct fields on saved forms; a full agent scores below 80% (R-04 H5) | Field-mapping accuracy, unsupported-claim rate, approval rate | 20 saved ATS form snapshots (offline replay, no submissions), 50 free-text questions | P1 |
| EXP-014 | 11 Track | A local funnel log (source, tailored or not, outcome) is enough to compare channels for one user (R-01 §Gaps 6-7) | Funnel conversion (user-recorded), logging completeness | Dogfooding by the maintainer | P2 |
| EXP-015 | 12 Market intelligence | A fixed-source-weight index removes at least 50% of week-on-week variance from connector outages (R-04 H6) | Variance ratio, false-alert rate, CI coverage | Backtest with simulated source dropout | P0 |
| EXP-016 | Cross-cutting (eval) | Two different LLMs labelling independently, with a third LLM adjudicating disagreements and no human in the loop, reach kappa at least 0.6 on calibration subsets (R-04 §Stage 7, adapted by D4); labeller accuracy is checked on a synthetic sanity subset with known ground truth | kappa, PABAK, % routed to the adjudicator, labeller accuracy on the sanity subset | 50-item calibration subset per task plus the synthetic sanity subset | P0 |
| EXP-017 | 10 Assisted apply (orchestration) | LangGraph adds measurable value over a hand-written state machine for the apply flow (ADR-0001 revisit) | Recovery from mid-flow failures, code size, test coverage | Local mock ATS forms | P2 (SPEC-003) |

---

## Open questions for the maintainer

Status 2026-12-12: the maintainer answered all eight (decisions D1 to D5). Answers below; the original question is kept in short form.

1. **Snapshot sources and LinkedIn posts.** RESOLVED (D1). The snapshot is non-commercial (the maintainer's personal LinkedIn posts and email, no revenue). Use all sources, including Adzuna, Reed, DWP Work Hub, HN and the opt-in search-proxy connectors, in aggregate only, with per-source attribution. Implemented as `publication: aggregate_ok | aggregate_noncommercial | never` plus `attribution` on every connector, and a `snapshot.use: noncommercial` setting required to include `aggregate_noncommercial` sources. Aggregates only, n<20 suppression, no full descriptions, no personal data. Residual risk: no provider has confirmed this reading in writing and terms can change; reviewed quarterly. See ADR-0002.
2. **Contacting Adzuna and Reed.** RESOLVED by D1 as a risk acceptance, not a permission: no outreach is required while the snapshot stays non-commercial. If revenue, sponsorship or paid distribution ever attaches to the snapshot, `use` must change and written permission becomes necessary first.
3. **ats-scrapers dependency.** RESOLVED (D3): adopt behind our own `Connector` interface. Verified 2026-12-12: PyPI `ats-scrapers` 0.4.0, MIT, active (last push 2026-12-11), covers the six default-on ATSs. Conditions (pin, base install only, no stealth extras, shared HTTP client via transport) in ADR-0003; first-party connectors remain the fallback.
4. **JobSpy.** RESOLVED (inferred from the brief's opt-in tier list and R-03 §5.6): ships, if at all, as an opt-in connector with no proxy rotation or circumvention features and `publication = never`, because it scrapes boards directly. The maintainer did not answer this one explicitly; confirm or change.
5. **LLM spend and privacy.** RESOLVED (D2): local by default. A cloud LLM receives only redacted CV text, and only after an explicit opt-in (config flag plus a first-use consent prompt). Recorded in THREAT_MODEL T-14 and README Privacy; detailed design lands in SPEC-002.
6. **Golden-set labelling effort.** RESOLVED (D4): no human adjudication. Two different LLMs label independently; a third LLM adjudicates disagreements; agreement is reported (kappa, PABAK); sets are called "silver (AI-labelled)" in all docs and reports. A small fixed synthetic sanity subset with ground truth known by construction is hand-verifiable. The maintainer's own CVs are not used as persona sources.
7. **Legal review.** DEFERRED (D5): a UK solicitor review of the snapshot publication model and the assisted-apply design happens before M7, not before M4.
8. **Seeds with licence limits.** RESOLVED (D5): yc-oss and Tech Nation lists are included only as opt-in seeds, each with a licence note; nothing from them is bundled by default.
