# R-02: Open-Source Landscape for Job Aggregation, Matching, and Assisted Apply

**Date:** 2026-12-12
**Author:** research agent (for JobForge)
**Overall confidence:** Medium-High for repo metadata (stars, licence, last push, all pulled from the GitHub API on 2026-12-12). Medium for architecture summaries (taken from READMEs and docs, not code review). Low-Medium for history and controversy claims (secondary press coverage, partly paywalled).

> Scope: an open-source, self-hosted tool for UK/London AI/ML roles. Pipeline: aggregation, storage, CV upload, matching with explanations, then human-approved assisted apply on Greenhouse, Lever, Ashby and Workable forms. Target licence is Apache-2.0. The current stack is Python, LangGraph, Gemini, SQLite/Postgres, an SBERT + BM25 prescreen, and MinHash dedup.

---

## Executive summary

1. **Aggregation has split into two camps.** Board scrapers (JobSpy) are useful but keep breaking under anti-bot pressure. "Straight from the ATS" aggregators (ats-scrapers, freehire, Job Seek) read the public Greenhouse, Lever, Ashby and Workable JSON endpoints. JobFunnel, the reference board scraper, was **archived** because "most job boards have moved to much more aggressive anti-automation" ([JobFunnel README](https://github.com/PaulMcInnis/JobFunnel)). For JobForge, the ATS-first route fits best: it is legal-risk-light, stable, and covers AI startups well.
2. **`ats-scrapers` (MIT, Python, async) is the strongest adopt-as-dependency candidate.** It covers dozens of ATS platforms behind one `Job` model, and its dataset is published under CC0 ([repo](https://github.com/kalil0321/ats-scrapers)). **JobSpy** (MIT, about 5.0k stars) stays useful as an *optional* LinkedIn/Indeed/Glassdoor adapter. Its issue tracker shows repeated 403/429 blocks and silent empty descriptions, so treat it as best-effort ([#445](https://github.com/speedyapply/JobSpy/issues/445), [#458](https://github.com/speedyapply/JobSpy/issues/458), [#270](https://github.com/speedyapply/JobSpy/issues/270)).
3. **Auto-apply has moved from "spray and pray" to HITL.** The two fastest-growing 2026 projects, career-ops and ai-job-search, both state that they **never submit**: the human presses Submit ([career-ops README](https://github.com/career-ops-hq/career-ops)). AIHawk, the 2024 auto-apply poster child, was relaunched in Nov 2026 as an ATS-form agent with per-site plugins. It published honest per-ATS success data: "Sent and confirmed rests on one send per site" ([docs/sites.md](https://github.com/feder-cr/Jobs_Applier_AI_Agent/blob/main/docs/sites.md)).
4. **For form filling, use deterministic extraction first and the LLM as a fallback, not an agent loop.** `ai-job-pilot` reports 42/42 verified Greenhouse fields and 82/82 Ashby+Lever fields with zero model calls ([repo](https://github.com/summitsingh/ai-job-pilot)). FormFilla shows a zero-LLM Hungarian-matching approach ([repo](https://github.com/AhmadHassan-BTed/FormFilla)). AIHawk's full agent loop costs 3 to 27 minutes per form ([sites.md](https://github.com/feder-cr/Jobs_Applier_AI_Agent/blob/main/docs/sites.md)). **Port the idea, then build on Playwright (Apache-2.0).**
5. **Matching projects rarely publish evaluations.** Resume-Matcher's "ATS score" is a deterministic weighted keyword/skills/title heuristic ([ats.py](https://github.com/srbhr/Resume-Matcher/blob/main/apps/backend/app/services/ats.py)). AIHawk is the only applier found that publishes a ranking metric: nDCG@10 = 0.683 ([sites.md](https://github.com/feder-cr/Jobs_Applier_AI_Agent/blob/main/docs/sites.md)). Nesta's UK skills extractor publishes NER F1 = 0.59 ([model card](https://nestauk.github.io/ojd_daps_skills/model_card)). JobForge can differentiate by **publishing its own eval**.
6. **Licence traps:** Skyvern, browser-use/workflow-use, Dossier, OpenResume and Lightpanda are **AGPL-3.0**. pyresparser and undetected-chromedriver are **GPL-3.0**. Job Seek's *data* is CC BY-NC. None of these should be vendored into an Apache-2.0 codebase.

---

## 1. Job scrapers and aggregators

| Repo | Stars | Last push | Licence | Lang | Architecture | Sources / UK fit | Anti-blocking | Strengths | Weaknesses / known breakage | Reuse | Apache-2.0 compat |
|---|---|---|---|---|---|---|---|---|---|---|---|
| [speedyapply/JobSpy](https://github.com/speedyapply/JobSpy) (python-jobspy; formerly Bunsly/cullenwatson) | 5,022 | 2026-11-20 | MIT | Python | `scrape_jobs()` runs one scraper per board concurrently and returns a pandas DataFrame. Also ships a CLI and an MCP server (`mcp-jobspy`) | LinkedIn, Indeed, Glassdoor, ZipRecruiter, Google, SEEK, Naukri, etc.; Indeed and Glassdoor take a `country_indeed` param (UK supported) | Round-robin proxies, `user_agent` override, `hours_old`; README: "Proxy support to bypass blocking" | Most-used Python board scraper; actively maintained; salary normalisation (`enforce_annual_salary`) | LinkedIn 429 "blocked: use a proxy" ([#445](https://github.com/speedyapply/JobSpy/issues/445)); blocked LinkedIn pages gave silently empty descriptions ([#458](https://github.com/speedyapply/JobSpy/issues/458)); Glassdoor 403 ([#270](https://github.com/speedyapply/JobSpy/issues/270), [#279](https://github.com/speedyapply/JobSpy/issues/279)); Google Jobs unavailable ([#284](https://github.com/speedyapply/JobSpy/issues/284), open); ZipRecruiter 429 ([#283](https://github.com/speedyapply/JobSpy/issues/283)). Scraping LinkedIn breaches its User Agreement ([LinkedIn UA §8.2](https://www.linkedin.com/legal/user-agreement)) | **Adopt as optional dependency**, off by default and behind a flag | Yes (MIT) |
| [kalil0321/ats-scrapers](https://github.com/kalil0321/ats-scrapers) (Stapply) | 229 | 2026-12-11 | MIT (code); dataset CC0 | Python | One `Job` schema; `get_scraper_for_url()` auto-detects the ATS; async-first (`afetch`); optional cloud-browser extra for Avature; hosted Parquet snapshot queryable via DuckDB | Workday, Greenhouse, Lever, Ashby, SmartRecruiters, iCIMS, Workable, Personio, Pinpoint, Teamtailor, Recruitee and more (README §sources) | Mostly public JSON APIs, so little blocking; a cloud browser only for boards that refuse HTTP | Closest match to JobForge's ATS-first need; daily dataset; maintained "so your code doesn't have to chase every change" | Young (created 2025-10); small community; part of a commercial product (Stapply), so watch for open-core drift | **Adopt as dependency** for ATS connectors, or port schema and URL detection | Yes |
| [strelov1/freehire](https://github.com/strelov1/freehire) | 3,989 | 2026-12-12 | MIT | Go | Crawler, normalise, dedupe on a stable key, then faceted search. HTTP API, CLI, MCP; claims 184 ATS platforms and 8.2M postings | Global tech jobs straight from ATSs | Source-direct crawling; Redis rate limiting | Large catalogue; open dedup design; free hosted API usable as a *source* | Go (no in-process reuse); Pro tier sells auto-apply; headline figures are self-reported | **Use hosted API as optional source; port dedup-key idea** | Yes (MIT) |
| [colophon-group/jobseek](https://github.com/colophon-group/jobseek) | 242 | 2026-12-12 | MIT code; **data CC BY-NC 4.0** | Python + TS | Company/board CSVs are the source of truth. Crawler (Postgres, Redis) publishes to Typesense, with S3 for descriptions. Company onboarding is done by coding-agent PRs | EU/CH-centric company watchlists (Monzo, Wise, etc.) | ATS APIs, sitemaps, structured data, rendered pages | Clean "company registry as CSV" pattern; public MCP and REST | Data licence is non-commercial; heavy infra | **Port idea** (company registry CSV + crawler type per board); do not redistribute data | Code yes; data no (NC) |
| [PaulMcInnis/JobFunnel](https://github.com/PaulMcInnis/JobFunnel) | 2,203 | 2025-12-10 | MIT | Python | YAML config, per-board scrapers, master CSV with status column, block lists | Had UK_ENGLISH locale (Indeed/Monster) | Static HTML + headers only | Good UX ideas (status column, company block list, max listing age) | **Archived**: "too slow, fragile, and operationally complex" under modern anti-bot | **Avoid** code; keep the UX lessons | Yes |
| [rainmanjam/jobspy-api](https://github.com/rainmanjam/jobspy-api) | 385 | 2025-05-29 | MIT | Python | FastAPI + Docker wrapper around JobSpy with API key auth and rate limiting | Same as JobSpy | Proxy pass-through | Shows a service-wrapping pattern | Stale (last push May 2025) | **Avoid** (just wrap JobSpy directly) | Yes |
| [amikai/openings-mcp](https://github.com/amikai/openings-mcp) | 111 | 2026-12-12 | MIT | Go | MCP server across job boards and career sites (Oracle Recruiting, ADP, Apple, Google, Amazon, etc.) | Mostly APAC/DK boards plus big-tech career sites | "low frequency"; ships no scraped data | Big-tech career-site adapters | Go; little UK coverage | **Port idea** only for big-tech career adapters | Yes |
| [spinlud/py-linkedin-jobs-scraper](https://github.com/spinlud/py-linkedin-jobs-scraper) | 500 | 2026-12-11 | MIT | Python | Selenium/CDP LinkedIn scraper | LinkedIn only | Session cookie (`li_at`) | Active | Breaches LinkedIn ToS; logged-in scraping risks account restriction | **Avoid** | Yes, but legal risk |

**Official public ATS endpoints (preferred over scraping):** [Greenhouse Job Board API](https://developers.greenhouse.io/job-board.html), [Lever Postings API](https://github.com/lever/postings-api), [Ashby public job posting API](https://developers.ashbyhq.com/docs/public-job-posting-api), [Workable API reference](https://workable.readme.io/reference/jobs-1). For Workable, which endpoints are unauthenticated for third parties has not been confirmed; flag before relying on it.

---

## 2. Auto-apply agents and form fillers

| Repo | Stars | Last push | Licence | Lang | Architecture | Form parsing / answer generation | HITL | History / what happened | User-reported issues | Reuse | Apache-2.0 compat |
|---|---|---|---|---|---|---|---|---|---|---|---|
| [feder-cr/Jobs_Applier_AI_Agent](https://github.com/feder-cr/Jobs_Applier_AI_Agent) (AIHawk; formerly `linkedIn_auto_jobs_applier_with_AI`, `Auto_Jobs_Applier_AIHawk`, `Jobs_Applier_AI_Agent_AIHawk`; GitHub API redirects the old names) | 32,834 | 2026-12-10 | MIT | Python | **Nov 2026 relaunch:** resume becomes a search; a local copy of a job "library" (38 public sources, about 6.2M postings); LLM scoring 1 to 5 ("Jev" ranker); user picks; real Firefox (invisible-playwright) with **one plugin/prompt per ATS**; screenshot plus "what the page said" kept per application | LLM agent loop over the page with per-site plugin hints; `browser_evaluate` as a last resort; send is "done only when the page says it was received" (commit 2026-12-10) | User selects jobs and "says yes once", then it submits unattended. Captchas are clicked, never solved; puzzles stop for the human | 2024: LinkedIn Easy Apply bot covered by [TechCrunch](https://techcrunch.com/2024/10/10/a-reporter-used-ai-to-apply-to-2843-jobs/) and [404 Media](https://www.404media.co/i-applied-to-2-843-roles-the-rise-of-ai-powered-job-application-bots/) (2,843 applications). A secondary report says LinkedIn blocked the author's account and restated its anti-automation policy ([hi-tech.mail.ru](https://hi-tech.mail.ru/news/115911-v-linkedin-nabirayut-populyarnost-boty/)); **unverified**, and TechCrunch's article does not mention it. An earlier README said third-party provider plugins were removed "due to copyright considerations" ([raw README, old path](https://raw.githubusercontent.com/feder-cr/Jobs_Applier_AI_Agent_AIHawk/main/README.md)). README commit history now only goes back to 2026-09-29, and the repo briefly hosted a different product ("Dots") in Oct 2026 before the AIHawk relaunch on 2026-11-04 (GitHub commits API). This suggests rewritten history; **interpret with care** | Most-commented issues are all "scrolls but does not apply" / setup failures ([#919](https://github.com/feder-cr/Jobs_Applier_AI_Agent/issues/919), [#137](https://github.com/feder-cr/Jobs_Applier_AI_Agent/issues/137), [#676](https://github.com/feder-cr/Jobs_Applier_AI_Agent/issues/676), [#1000](https://github.com/feder-cr/Jobs_Applier_AI_Agent/issues/1000)); ignored local-LLM config ([#591](https://github.com/feder-cr/Jobs_Applier_AI_Agent/issues/591)) | **Port ideas:** per-ATS plugin prompts, closed-posting detection, confirmation-by-page-text, the sites.md honesty table. **Avoid** the unattended-submit default; the paid router key (OrcaRouter) and affiliate proxy sponsor are misaligned with self-hosting | Yes (MIT), but the codebase is volatile |
| [career-ops-hq/career-ops](https://github.com/career-ops-hq/career-ops) (was santifer/career-ops) | 88,059 (created 2026-04-04; growth suspiciously fast, see note) | 2026-12-12 | MIT | JS (Node) | Runs inside an AI CLI (Claude Code, Codex, OpenCode). A-H evaluation blocks, portal scanner (180+ companies on Ashby, Greenhouse, Lever, Wellfound), Playwright HTML-to-PDF, TUI dashboard, dedup and repost detection | Drafts answers per field; `prepare-application.mjs` "never POSTs" | **Strict HITL**: "You press Submit"; no mail transport in the codebase; recommends against applying below 4.0/5 | New; renamed org | Not reviewed (out of time box) | **Port ideas:** per-requirement weight provenance (JD wording vs. estimate), legitimacy/repost check, work-auth hard blocker, anti-fabrication check against CV facts | Yes |
| [ai-job-search-dev/ai-job-search](https://github.com/ai-job-search-dev/ai-job-search) | 75,684 (created 2026-03-18; see note) | 2026-12-12 | MIT | Python | Claude Code commands `/scrape`, `/rank`, `/apply`; board adapters live in a separate `community-portals` repo, one folder per country; LaTeX CV/cover; drafter-reviewer pipeline | LLM drafts; ATS parseability check via pypdf | Human applies | Author reports 69 applications, 20 first interviews, 1 offer (self-reported) | Not reviewed | **Port ideas:** community portal-per-country layout (a UK folder), drafter-reviewer loop, ATS parseability check | Yes |
| [summitsingh/ai-job-pilot](https://github.com/summitsingh/ai-job-pilot) | 6 | 2026-10-23 | MIT | Python | Extract form to JSON, then deterministic pattern/template mapping, then **at most one** strict-JSON LLM call for leftovers, then deterministic fill with read-back verification. Drives Chrome over CDP | Unknown fields map to `skip` (never invents); `facts.json` is the source of truth | `--no-submit` dry run; `result.json` with confirmation evidence | n/a (tiny, new) | Reports Workable 7/9 (address autocomplete failed) | **Port the architecture** (exactly JobForge's four ATSs). Verify the claims yourself; low bus factor | Yes |
| [AhmadHassan-BTed/FormFilla](https://github.com/AhmadHassan-BTed/FormFilla) | 4,620 | 2026-12-06 | MIT | TS (extension) | DOM scan, then normalise, then **Kuhn-Munkres bipartite matching** of fields to profile, then framework-safe setters (React/Vue) and `DataTransfer` file upload; repeated-block (work/education) detection | Zero-LLM, regex and dictionary signals | User triggers fill | Sponsored by Zapply (commercial) | Not reviewed | **Port ideas:** global assignment instead of greedy matching; native setter + synthetic events; repeated-block detection | Yes |
| [GodsScion/Auto_job_applier_linkedIn](https://github.com/GodsScion/Auto_job_applier_linkedIn) | 3,083 | 2026-11-08 | MIT | Python | Selenium + local Flask control panel; LinkedIn Easy Apply; optional AI answers | Selenium selectors | Runs unattended ("100+ jobs in under an hour") | Ongoing | Chrome-version breakage ([#90](https://github.com/GodsScion/Auto_job_applier_linkedIn/issues/90), [#38](https://github.com/GodsScion/Auto_job_applier_linkedIn/issues/38), [#55](https://github.com/GodsScion/Auto_job_applier_linkedIn/issues/55)); "fails to open LinkedIn" ([#79](https://github.com/GodsScion/Auto_job_applier_linkedIn/issues/79)) | **Avoid** (LinkedIn ToS, brittle Selenium) | Yes, but legal risk |
| [wodsuz/EasyApplyJobsBot](https://github.com/wodsuz/EasyApplyJobsBot) | 844 | 2026-05-18 | NOASSERTION (unclear) | Python | LinkedIn/Glassdoor Easy Apply bot | Selectors | Unattended | — | — | **Avoid** (unclear licence) | Unknown |
| [NathanDuma/LinkedIn-Easy-Apply-Bot](https://github.com/NathanDuma/LinkedIn-Easy-Apply-Bot) | 257 | 2023-06-11 | none | Python | Selenium | Selectors | Unattended | Abandoned | — | **Avoid** (no licence means all rights reserved) | **No** |

> **Star-count caution:** career-ops (88k in about 8 months) and ai-job-search (76k in about 9 months) show growth far above comparable tools such as Resume-Matcher (29.6k over several years). Inflation or bot-starring cannot be ruled out. **Do not use stars as a quality signal** here. *Uncertainty: high.*

---

## 3. CV/resume parsing and job-CV matching

| Repo | Stars | Last push | Licence | Lang | Method | Published evaluation | Strengths | Weaknesses | Reuse | Apache-2.0 compat |
|---|---|---|---|---|---|---|---|---|---|---|
| [srbhr/Resume-Matcher](https://github.com/srbhr/Resume-Matcher) | 29,581 | 2026-12-11 | Apache-2.0 | Python (FastAPI) + Next.js | LLM tailoring (100+ providers incl. Ollama); **deterministic ATS score** = 0.40 keyword + 0.20 skills coverage + 0.15 title match + 0.15 section completeness + 0.10 date consistency ([ats.py](https://github.com/srbhr/Resume-Matcher/blob/main/apps/backend/app/services/ats.py)); pdfminer round-trip "ATS check" | None found (heuristic weights, not validated against outcomes) | Same licence as JobForge; explainable sub-scores; anti-fabrication prompt rules; MCP server | Score is keyword-centric; no semantic ranker eval | **Adopt/port** the ATS-parse round-trip and explainable sub-score breakdown (same licence, so copying with NOTICE is fine) | **Yes (same licence)** |
| [xitanggg/open-resume](https://github.com/xitanggg/open-resume) | 9,014 | 2024-10-29 | **AGPL-3.0** | TS | Client-side PDF resume parser (heuristic feature scoring per section) | Parser test cases, no benchmark | Good heuristic parser design | Stale; AGPL | **Avoid code**; port the high-level idea only | **No** |
| [OmkarPathak/pyresparser](https://github.com/OmkarPathak/pyresparser) | 957 | 2023-09-13 | **GPL-3.0** | Python | spaCy + NLTK NER + regex | None | Simple | Abandoned; old spaCy pins; GPL | **Avoid** | **No** |
| [IvanIsCoding/ResuLLMe](https://github.com/IvanIsCoding/ResuLLMe) | 475 | 2026-07-17 | MIT | Python (Streamlit) | LLM converts CV to JSON Resume, then Jinja/LaTeX templates | None | JSON Resume schema as the interchange format | Small scope | **Port idea**: use JSON Resume as the canonical CV schema | Yes |
| [TechWolf/JobBERT-v2](https://huggingface.co/TechWolf/JobBERT-v2) (HF model, not a repo) | n/a | — | MIT (HF metadata) | sentence-transformers | all-mpnet-base-v2 fine-tuned on job titles paired with skills; asymmetric title encoder ([paper](https://arxiv.org/abs/2507.21609)) | Paper reports title-normalisation/retrieval results (not re-checked here) | Drop-in for JobForge's SBERT prescreen; ONNX build exists ([onnx-community](https://huggingface.co/onnx-community/JobBERT-v2-ONNX)) | Title-focused, not full-JD vs CV | **Adopt as optional model**: A/B against current SBERT in the prescreen eval | Yes |
| AIHawk ranker "Jev" (inside AIHawk) | — | — | MIT | — | LLM-as-judge: "is it in line with you?" with a confidence-derived 1-5 score | **nDCG@10 = 0.683** (vs 0.569 before), 0.4 wrong jobs in top 10, "graded blind on real postings" ([sites.md](https://github.com/feder-cr/Jobs_Applier_AI_Agent/blob/main/docs/sites.md)) | The only applier found with a published ranking metric | Dataset not published; routed through a paid service | **Port eval methodology** (blind graded nDCG@10) | n/a |
| Person-Job-Fit research code ([flust/DPGNN](https://github.com/flust/DPGNN), [hyp1231/SHPJF](https://github.com/hyp1231/SHPJF)) | 16 / 7 | 2022 | none | Python | GNN / behaviour-sequence PJF models trained on proprietary recruitment logs | Paper metrics on private data | Academic baselines | No licence, no data, stale | **Avoid** | **No** (unlicensed) |

**Observation:** No open-source project found publishes a **public, reproducible CV-JD matching benchmark** with explanations. Resume-Matcher's score is heuristic. AIHawk's nDCG uses private data. *Confidence: medium*: GitHub search for "resume job matching benchmark dataset" returned nothing relevant.

---

## 4. Job-market analytics / skills extraction

| Repo | Stars | Last push | Licence | Lang | Method | Evaluation | UK relevance | Reuse | Apache-2.0 compat |
|---|---|---|---|---|---|---|---|---|---|
| [nestauk/ojd_daps_skills](https://github.com/nestauk/ojd_daps_skills) (Nesta Skills Extractor) | 162 | 2025-06-09 | MIT | Python | spaCy NER (skill / multiskill / experience / benefit), SVM multiskill splitter, then all-MiniLM-L6-v2 embedding to **ESCO** or **Lightcast** taxonomy (cosine > 0.7, else parent level) | NER partial-match F1: skill 0.612, all 0.590; multiskill SVM 94% accuracy; no mapping-accuracy metric ([model card](https://nestauk.github.io/ojd_daps_skills/model_card)) | Trained on Nesta's Open Jobs Observatory adverts (UK project; the model card does not state "UK" explicitly) | **Adopt (optional)** or port the taxonomy-mapping step for the skills-trend dashboards | Yes |
| [AnasAito/SkillNER](https://github.com/AnasAito/SkillNER) | 217 | 2024-01-28 | MIT | Python | Rule-based spaCy PhraseMatcher over the EMSI/Lightcast skills DB | None published | Generic | **Port idea** only (needs the 800 MB `en_core_web_lg`; stale) | Yes |
| [eatmoreduck/boss-zhipin-scraper](https://github.com/eatmoreduck/boss-zhipin-scraper) | 1,876 | 2026-12-01 | MIT | Python | CDP scraper plus salary/skill analysis | None | China only | **Avoid** (irrelevant market) | Yes |
| ats-scrapers hosted Parquet (see §1) | — | daily | CC0 data | — | DuckDB over the full snapshot | — | Global incl. UK ATS postings | **Adopt** as a market-level baseline for skills-trend comparisons | Yes (CC0; underlying posting text is the employers' copyright) |

---

## 5. Browser-agent frameworks for form filling

| Framework | Stars | Last push | Licence | Lang | Maturity | Fit for JobForge assisted-apply |
|---|---|---|---|---|---|---|
| [microsoft/playwright-python](https://github.com/microsoft/playwright-python) / [playwright](https://github.com/microsoft/playwright) | 15,175 / 102,375 | 2026-12-11 / 12 | **Apache-2.0** | Python / TS | Very high; industry standard | **Recommended foundation.** Deterministic fill, `set_input_files`, headed mode for HITL review, traces/screenshots for audit. Same licence |
| [microsoft/playwright-mcp](https://github.com/microsoft/playwright-mcp) | 40,940 | 2026-12-11 | Apache-2.0 | TS | High | Good for an optional LLM fallback that reads the accessibility tree; not needed in the core path |
| [browser-use/browser-use](https://github.com/browser-use/browser-use) | 123,291 | 2026-12-12 | MIT | Python | High popularity; product is pivoting toward "stealth browser infrastructure" and its paid cloud (README) | Possible LLM fallback for unknown ATS forms. Its stealth/anti-bot focus conflicts with JobForge's respectful-automation stance; quickstart pushes a cloud API key |
| [browserbase/stagehand](https://github.com/browserbase/stagehand) | 26,305 | 2026-12-12 | MIT | TS | High | Good `act/extract/observe` primitives, but TypeScript and Browserbase-oriented; poor fit for a Python stack |
| [Skyvern-AI/skyvern](https://github.com/Skyvern-AI/skyvern) | 23,660 | 2026-12-12 | **AGPL-3.0** | Python | High; has a job-application demo (README §"Automate the job application process") | **Avoid embedding** (AGPL). Port vision-plus-DOM ideas only |
| [browser-use/workflow-use](https://github.com/browser-use/workflow-use) | 4,277 | 2026-12-11 | **AGPL-3.0** | Python | Medium | Avoid (AGPL); the record-then-replay idea is relevant |
| [nanobrowser/nanobrowser](https://github.com/nanobrowser/nanobrowser) | 14,536 | 2026-12-04 | Apache-2.0 | TS (extension) | Medium | Interesting for an "in your own logged-in browser" HITL extension later |
| [steel-dev/steel-browser](https://github.com/steel-dev/steel-browser) | 8,092 | 2026-12-11 | Apache-2.0 | TS | Medium | Self-hosted browser sandbox; unnecessary at single-user scale |
| [lavague-ai/LaVague](https://github.com/lavague-ai/LaVague) | 6,405 | 2025-01-21 | Apache-2.0 | Python | **Stale** (no push since Jan 2025) | Avoid |
| [Kaliiiiiiiiii-Vinyzu/patchright](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright), [daijro/camoufox](https://github.com/daijro/camoufox) (MPL-2.0), [undetected-chromedriver](https://github.com/ultrafunkamsterdam/undetected-chromedriver) (GPL-3.0) | 5,409 / 14,396 / 12,928 | — | Apache / MPL / GPL | — | Anti-detection tooling | **Avoid**: evading bot detection on ATS forms is an ethical and ToS risk and undermines the HITL positioning |
| [lightpanda-io/browser](https://github.com/lightpanda-io/browser) | 43,139 | 2026-12-12 | **AGPL-3.0** | Zig | Medium | Avoid (AGPL; ATS forms need full Chromium fidelity) |

---

## Reuse recommendations

### Adopt (as dependency)
| What | Why |
|---|---|
| **Playwright (Python)** | Apache-2.0, mature, deterministic; every robust filler surveyed (ai-job-pilot, career-ops PDF, AIHawk's invisible-playwright) is built on Playwright or CDP |
| **ats-scrapers** | MIT; covers Greenhouse, Lever, Ashby, Workable and many more under one schema; async fits the LangGraph Scout; replaces hand-rolled career-page connectors. Pin the version and wrap it behind JobForge's connector interface so it can be swapped out |
| **python-jobspy** (optional, off by default) | MIT; only maintained Python LinkedIn/Indeed/Glassdoor adapter. Gate it behind a config flag with explicit ToS warning; treat empty descriptions as failures (see [#458](https://github.com/speedyapply/JobSpy/issues/458)) |
| **JobBERT-v2** (optional model) | MIT; A/B it against the current SBERT in the prescreen using JobForge's own eval set |
| **ojd-daps-skills** (optional) | MIT; ESCO-mapped skills for the London AI/ML skills-trend analytics; published F1 sets realistic expectations |

### Port (re-implement the idea; no code copying needed)
| Idea | Source |
|---|---|
| Deterministic-first form fill: extract form to JSON, pattern map, then one strict-JSON LLM call for leftovers, `skip` unknowns, read-back verification, `result.json` with confirmation evidence | [ai-job-pilot](https://github.com/summitsingh/ai-job-pilot) |
| Global field-to-profile assignment (Hungarian), framework-safe setters, repeated-block detection | [FormFilla](https://github.com/AhmadHassan-BTed/FormFilla) |
| One plugin/prompt per ATS; closed-posting detection (e.g. Greenhouse `?error=true`); success = confirmation page text, not Submit click; public per-ATS status table | [AIHawk sites.md](https://github.com/feder-cr/Jobs_Applier_AI_Agent/blob/main/docs/sites.md) |
| "Never POST" HITL guarantee; requirement-weight provenance; posting-legitimacy/repost check; work-auth hard blocker (relevant to UK sponsorship); anti-fabrication check of CV numbers against the source CV | [career-ops](https://github.com/career-ops-hq/career-ops) |
| Explainable ATS sub-scores and PDF parse round-trip | [Resume-Matcher](https://github.com/srbhr/Resume-Matcher) (Apache-2.0, so direct reuse is also legal with NOTICE) |
| Company registry as a versioned CSV, one crawler type per board | [Job Seek](https://github.com/colophon-group/jobseek) |
| Community "portals per country" folder (seed a `uk/` set) | [ai-job-search](https://github.com/ai-job-search-dev/ai-job-search) |
| Blind-graded nDCG@10 for ranking quality | AIHawk |

### Avoid
| What | Why |
|---|---|
| Skyvern, workflow-use, Dossier, OpenResume, Lightpanda | AGPL-3.0, incompatible with distributing Apache-2.0 JobForge |
| pyresparser, undetected-chromedriver | GPL-3.0, and stale or anti-detection |
| LinkedIn Easy Apply bots (GodsScion, wodsuz, NathanDuma, etc.) | LinkedIn User Agreement prohibits bots/automation; accounts get restricted; selectors break with every Chrome/LinkedIn change; unlicensed repos are all-rights-reserved |
| Stealth/anti-detect browsers (patchright, camoufox, browser-use "stealth") | Conflicts with HITL, respectful-automation positioning; escalates arms race with ATS captchas (AIHawk notes DataDome blocks after bulk reads) |
| Unattended bulk submission | Reputational/ToS risk; press coverage framed AIHawk users as "spammers" ([The Verge](https://www.theverge.com/2024/10/10/24266898/ai-is-enabling-job-seekers-to-think-like-spammers)) |
| Job Seek data | CC BY-NC 4.0; blocks commercial reuse |

---

## Lessons from failed or abandoned projects

1. **Board scraping decays; ATS APIs don't (as much).** JobFunnel was archived because board HTML scraping became "too slow, fragile, and operationally complex" ([README](https://github.com/PaulMcInnis/JobFunnel)). JobSpy survives only through constant patching, and its Google Jobs path remains broken ([#284](https://github.com/speedyapply/JobSpy/issues/284)). **Make public ATS endpoints primary and boards secondary.**
2. **Silent partial failure is the worst failure.** JobSpy returned empty descriptions when LinkedIn blocked job pages ([#458](https://github.com/speedyapply/JobSpy/issues/458)). AIHawk once counted a Submit click as success until it switched to confirmation-page detection (commit 2026-12-10). **Every stage should emit an explicit status (filled / confirmed / blocked / failed) with evidence.**
3. **Selenium + Easy Apply bots die on browser updates.** GodsScion's open issues are dominated by Chrome-version and connection errors. AIHawk's 2024 issues are dominated by "scrolls but never applies". **Pin browser versions (Playwright bundles its own) and keep selectors in per-ATS plugins with tests against saved HTML fixtures.**
4. **Agent loops are slow and costly on real forms.** AIHawk reports 3 to 27 minutes and 0.4 to 3.3 cents per form, step limits of 150 exhausted, and loops "pressing keys that scrolled nothing" ([sites.md](https://github.com/feder-cr/Jobs_Applier_AI_Agent/blob/main/docs/sites.md)). **Deterministic-first with an LLM fallback is both cheaper and more reliable.**
5. **Captchas and bot walls are a stop sign, not a puzzle.** AIHawk stops on reCAPTCHA image puzzles, Turnstile and DataDome, and hands them back to the human. **JobForge should do the same by design.**
6. **Reputation and platform risk.** AIHawk's virality brought press framing of bot applicants as spam, and LinkedIn's stated anti-automation stance (account block: *unverified*). The repo has been renamed several times and its history appears rewritten. **Position JobForge as "assisted, human-approved, low-volume", and never automate LinkedIn.**
7. **Fabrication is the core trust risk.** career-ops, Resume-Matcher, ai-job-pilot and Dossier all explicitly add "never invent facts" guards. This validates JobForge's existing `_validate_against_inventory` check; extend it to form answers.
8. **Monetisation drift.** Several "open" tools gate the valuable parts (freehire Pro auto-apply, Job Seek Pro "Narrowed", AIHawk's paid router, FormFilla's sponsor). **Keep JobForge's core loop fully self-hostable with BYO keys.**

---

## Sources

- GitHub API repo metadata (stars, `pushed_at`, licence, language, archived), queried 2026-12-12 via `gh api repos/<owner>/<repo>` for every repo listed above.
- JobSpy: https://github.com/speedyapply/JobSpy; issues #270, #279, #283, #284, #445, #458 (URLs inline).
- JobFunnel: https://github.com/PaulMcInnis/JobFunnel
- ats-scrapers: https://github.com/kalil0321/ats-scrapers
- freehire: https://github.com/strelov1/freehire
- Job Seek: https://github.com/colophon-group/jobseek
- jobspy-api: https://github.com/rainmanjam/jobspy-api
- openings-mcp: https://github.com/amikai/openings-mcp
- py-linkedin-jobs-scraper: https://github.com/spinlud/py-linkedin-jobs-scraper
- Greenhouse Job Board API: https://developers.greenhouse.io/job-board.html
- Lever Postings API: https://github.com/lever/postings-api
- Ashby public job posting API: https://developers.ashbyhq.com/docs/public-job-posting-api
- Workable API reference: https://workable.readme.io/reference/jobs-1
- AIHawk: https://github.com/feder-cr/Jobs_Applier_AI_Agent; https://github.com/feder-cr/Jobs_Applier_AI_Agent/blob/main/docs/sites.md; issues #137, #591, #676, #919, #1000
- AIHawk old README: https://raw.githubusercontent.com/feder-cr/Jobs_Applier_AI_Agent_AIHawk/main/README.md
- TechCrunch (2024-10-10): https://techcrunch.com/2024/10/10/a-reporter-used-ai-to-apply-to-2843-jobs/
- 404 Media: https://www.404media.co/i-applied-to-2-843-roles-the-rise-of-ai-powered-job-application-bots/ (partly paywalled)
- The Verge: https://www.theverge.com/2024/10/10/24266898/ai-is-enabling-job-seekers-to-think-like-spammers (headline only; not fetched)
- Business Insider: https://www.businessinsider.com/aihawk-applies-jobs-for-you-linkedin-risks-inaccuracies-mistakes-2024-11 (fetch blocked; headline only)
- hi-tech.mail.ru (LinkedIn account block claim, unverified): https://hi-tech.mail.ru/news/115911-v-linkedin-nabirayut-populyarnost-boty/
- LinkedIn User Agreement: https://www.linkedin.com/legal/user-agreement
- career-ops: https://github.com/career-ops-hq/career-ops
- ai-job-search: https://github.com/ai-job-search-dev/ai-job-search
- ai-job-pilot: https://github.com/summitsingh/ai-job-pilot
- FormFilla: https://github.com/AhmadHassan-BTed/FormFilla
- GodsScion applier: https://github.com/GodsScion/Auto_job_applier_linkedIn; issues #38, #55, #79, #90
- EasyApplyJobsBot: https://github.com/wodsuz/EasyApplyJobsBot
- NathanDuma bot: https://github.com/NathanDuma/LinkedIn-Easy-Apply-Bot
- Resume-Matcher: https://github.com/srbhr/Resume-Matcher; https://github.com/srbhr/Resume-Matcher/blob/main/apps/backend/app/services/ats.py
- OpenResume: https://github.com/xitanggg/open-resume
- pyresparser: https://github.com/OmkarPathak/pyresparser
- ResuLLMe: https://github.com/IvanIsCoding/ResuLLMe
- JobBERT-v2: https://huggingface.co/TechWolf/JobBERT-v2; https://arxiv.org/abs/2507.21609; https://huggingface.co/onnx-community/JobBERT-v2-ONNX
- DPGNN / SHPJF: https://github.com/flust/DPGNN; https://github.com/hyp1231/SHPJF
- Nesta Skills Extractor: https://github.com/nestauk/ojd_daps_skills; https://nestauk.github.io/ojd_daps_skills/model_card
- SkillNER: https://github.com/AnasAito/SkillNER
- Dossier: https://github.com/AienTech/dossier
- JobSync: https://github.com/Gsync/jobsync
- Playwright: https://github.com/microsoft/playwright; https://github.com/microsoft/playwright-python; https://github.com/microsoft/playwright-mcp
- browser-use: https://github.com/browser-use/browser-use; workflow-use: https://github.com/browser-use/workflow-use
- Stagehand: https://github.com/browserbase/stagehand
- Skyvern: https://github.com/Skyvern-AI/skyvern
- nanobrowser: https://github.com/nanobrowser/nanobrowser
- Steel: https://github.com/steel-dev/steel-browser
- LaVague: https://github.com/lavague-ai/LaVague
- patchright / camoufox / undetected-chromedriver / lightpanda: https://github.com/Kaliiiiiiiiii-Vinyzu/patchright; https://github.com/daijro/camoufox; https://github.com/ultrafunkamsterdam/undetected-chromedriver; https://github.com/lightpanda-io/browser

Also surfaced but not assessed in depth: [Gsync/jobsync](https://github.com/Gsync/jobsync) (MIT, 1.6k stars, self-hosted tracker + AI match, TS) and [AienTech/dossier](https://github.com/AienTech/dossier) (AGPL-3.0, 5.9k stars, self-hosted tailoring; uses JSearch/Adzuna/freehire as sources). Both are useful product-UX references.

---

## Methodology

1. **Discovery:** `gh search repos` with topic and keyword queries (`topic:job-scraper`, `topic:job-search`, `topic:resume-parser`, `topic:auto-apply`, "job scraper", "resume parser", "resume matching", "job application autofill", "linkedin easy apply", "person job fit", and others), sorted by stars, plus known names (JobSpy, JobFunnel, AIHawk, Resume-Matcher, browser frameworks).
2. **Metadata:** `gh api repos/<repo>` for stars, `pushed_at`, `created_at`, SPDX licence, language and archived flag. Renames were detected via API redirects (e.g. `feder-cr/linkedIn_auto_jobs_applier_with_AI` resolves to `feder-cr/Jobs_Applier_AI_Agent`; `santifer/career-ops` resolves to `career-ops-hq/career-ops`; `cullenwatson/JobSpy` resolves to `speedyapply/JobSpy`).
3. **Architecture:** READMEs and selected docs/source files were downloaded via the GitHub API into a session scratch directory and read as **data** (no repo cloned or executed). Specific files: AIHawk `docs/sites.md`, Resume-Matcher `services/ats.py`.
4. **Issues/history:** `gh issue list` sorted by comments and keyword-filtered for blocking; `gh api commits?path=README.md` for AIHawk history.
5. **Web:** WebSearch and WebFetch for press coverage (TechCrunch, 404 Media; Business Insider was blocked), the Nesta model card, and JobBERT-v2.
6. **Limitations:** No code was executed, so reliability claims (e.g. ai-job-pilot "42/42 fields", AIHawk nDCG, freehire "8.2M postings") are **self-reported by maintainers**. Star counts for some 2026 repos look anomalous. Licence compatibility is a general engineering reading, not legal advice. The LinkedIn account-ban claim for AIHawk's author could not be corroborated.
