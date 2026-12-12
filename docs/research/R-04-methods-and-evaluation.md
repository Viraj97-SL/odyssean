# R-04: Methods and Evaluation for a Self-Hosted UK AI/ML Job Pipeline

- **Date:** 2026-12-12
- **Scope:** Candidate methods, datasets, metrics and experiments for each pipeline stage of an open-source, self-hosted Python tool for UK/London AI/ML jobs.
- **Current baseline:** SBERT dense + BM25 + skill-overlap ensemble prescreen, then Gemini LLM scoring. MinHash dedup with title excluded from shingles. Regex salary parsing. Rule-based role classifier.
- **Overall confidence:** **Medium.** Academic findings for skill extraction, dedup and reranking are well sourced. Public person–job matching benchmarks are small, often non-English or silver-labelled, and several numbers below come from vendor blogs (flagged). Several 2026 arXiv preprints are cited from abstracts or search snippets only and have not been read in full (flagged as *[snippet]*).

---

## Executive summary

1. **Skill extraction: build on taxonomy linking, not span tagging.** In few-shot span extraction, LLMs still score below supervised models: 25.0 strict F1 for GPT-3.5 on SkillSpan against 62.6 for ESCOXLM-R [3]. LLMs do better on "relaxed" matching and on complex mentions. For a job-matching tool, what matters is linking text to a canonical skill (ESCO or Lightcast). Bi-encoders trained on LLM-generated synthetic data are cheap and strong at this, gaining +15–25 pts RP@5 [6][7]. Recommendation: a local bi-encoder (JobBERT-v2 / ConTeXT-match-style) against ESCO, with an LLM fallback only for low-confidence postings.
2. **Attribute extraction: LLM classifiers are accurate here when there is a label set.** Remote/hybrid classification reaches 93–99% accuracy with fine-tuned or prompted LLMs [11][12]. Salary should be handled as *extract then normalise*: an LLM or regex extracts spans, then deterministic code handles period, currency and range midpoint [9][10]. Visa sponsorship should be checked against the Home Office Register of Licensed Sponsors, not inferred from text alone.
3. **Dedup: MinHash alone is not enough for cross-board job ads.** Engelbach et al. found that text overlap reaches F1 0.55 and text embeddings 0.63, while IDF-weighted skill overlap reaches 0.90 and a combined skill-centric score 0.94 [13]. Textkernel uses MinHash candidate generation followed by an ML pair classifier [14]. Add a pair-classification stage after LSH, built on skills, company and location.
4. **CV parsing: tool choice is document-dependent, and the published benchmarks are vendor-run.** Use Docling (MIT) or PyMuPDF as the default for born-digital CVs. Evaluate Marker only if layout quality is poor, and note its licence [17][18]. Use Presidio + GLiNER for PII redaction, scored with F2, because recall matters more than precision [19][20][21].
5. **Matching: a cascade of bi-encoder → cross-encoder → LLM is the industry pattern.** LinkedIn distils an LLM judge into smaller rankers [24][25]. A cross-encoder such as bge-reranker-v2-m3 is roughly 10x cheaper than LLM listwise reranking, and the gains from LLM listwise are mixed [26][27]. On one public graded benchmark, a small LLM judge was *not* significantly better than embeddings and was about 850x slower [23] *[snippet]*. Experiment: insert a cross-encoder stage and measure nDCG@10 and Gemini spend.
6. **Bias is real and depends on the model.** Name-based audits show intersectional bias in embedding/LLM resume ranking [29][30]. Newer models show smaller gaps [31] *[snippet]*. The ICO's 2024 audit outcomes report and the DSIT guidance expect bias monitoring and data minimisation [32][33]. For a job-seeker-side tool the legal exposure is lower than for an employer-side screen, but name/PII redaction before LLM scoring is cheap insurance.
7. **Form-filling agents are not reliable yet.** FormFactory reports under 5% end-to-end form accuracy, with field localisation and field–value alignment as the main bottlenecks [34]. FormGym reports similar results [35]. Use a deterministic field-mapping layer with a human approval step. Use LLMs only for free-text answers, grounded in the CV with cited evidence.
8. **Analytics: treat source mix as a selection-bias problem.** Online job ads over-represent some occupations [38][39]. The ONS publishes Adzuna/Textkernel-based indicators only as "official statistics in development" [40]. Use Wilson/Bayesian intervals and shrinkage for small weekly cells, and report per-source and source-mix-adjusted series side by side.
9. **Evaluation: LLM-assisted labelling plus a human-adjudicated subset is defensible.** LLM–human κ often falls within the human–human range when guidelines are refined [42][43]. Model–model agreement predicts which items need human review [44]. Report κ *and* PABAK or percent agreement, because skewed labels depress κ.

---

## Stage 1 — Job posting information extraction

### Evidence
- **SkillSpan** (NAACL 2022): 14.5K sentences and 12.5K+ hard and soft skill spans from English job postings [1]. A weak-supervision follow-up reports JobBERT at 49.4 strict / 74.4 loose F1 on SkillSpan subsets [2].
- **LLM vs supervised** (Nguyen et al., 2024): a benchmark of six datasets (SkillSpan, Green, Fijo, Sayfullina, Kompetencer, Gnehm). Supervised ESCOXLM-R strict F1: SkillSpan 62.6, Green 51.2, Sayfullina 92.2. Best GPT-3.5 few-shot strict F1: 25.0, 32.0 and 39.0 on the same datasets. Relaxed F1 is much higher, for example 74.0 on Green. Few-shot LLMs beat the supervised model only on Fijo [3].
- **ESCOXLM-R**: ESCO-pretrained XLM-R-large, state of the art on 6 of 9 job-market datasets, Apache-2.0 weights [4].
- **Taxonomy linking (XMLC)**: Decorte et al. 2023 used LLM-generated synthetic sentences per ESCO skill to train a contrastive bi-encoder, gaining +15–25 pts R-Precision@5 [6]. An LLM-at-both-ends zero-shot ESCO matcher was also proposed [5]. JOBSKAPE generates synthetic postings for skill matching [8]. **Skill-XL** (2025) adds exhaustive sentence-level ESCO annotations. Its ConTeXT-match bi-encoder and JobBERT-v2 report state-of-the-art results at low cost [7].
- **Lightcast Open Skills**: 33–34K skills, free with attribution. Extraction is metered on the free tier (reported as about 50 docs/month; verify) [15].
- **Salary**: Nesta's `ojd_daps_salaries` annualises UK job-ad salaries [9]. WageExtract uses a DeBERTa pay-frequency classifier, then annualises the midpoint with outlier removal [10].
- **Remote/hybrid**: Hansen et al. fine-tuned a model on about 30K human labels and report 98–99% accuracy across hundreds of millions of postings [11]. Another study reports a 93% lower bound for 3-way WFH classification on hard cases [11b]. A 2025 study extracted remote work, pay, education and experience from 1.2M postings with DistilBERT + RAG and reports "reasonable" accuracy, with ambiguity limits [12].
- **Seniority**: no dedicated public benchmark found (**gap**). Treat it as a 4–5-class classification task (intern / junior / mid / senior / lead+) and label your own set.

### Methods

| Method | Pros | Cons | Cost |
|---|---|---|---|
| A. Regex + dictionary (current) + ESCO/Lightcast alias lookup | Deterministic, free, explainable | Low recall on paraphrase; alias list maintenance | ~0 |
| B. Bi-encoder taxonomy linking (JobBERT-v2 / ConTeXT-match / ESCO-embedding kNN over sentences) | Local, fast on CPU, canonical IDs, strong RP@k | Needs a threshold; ESCO lacks some new AI terms (e.g. "LangGraph") | CPU minutes per 1K posts |
| C. LLM structured extraction (Gemini Flash, JSON schema) for skills + seniority + salary + remote + visa | One call covers every field; handles nuance | Span-level F1 below supervised; schema-valid ≠ correct [45]; per-post cost | ~1–2K tokens/post |
| D. Hybrid: B for skills, small classifier or LLM for enums, deterministic salary normaliser, sponsor-register lookup | Best cost/accuracy balance; auditable | More components | Low |

### Recommended experiment
- **H1:** Bi-encoder ESCO linking (B) matches or beats Gemini Flash extraction (C) on skill-set F1 at less than 5% of the cost.
- **Dataset:** 200 UK AI/ML postings from the pipeline DB, with skills labelled as canonical IDs by LLM pre-labelling and human correction (see Stage 7). Also evaluate on public SkillSpan for an external sanity check.
- **Metrics:** micro/macro F1 on the canonical skill *set* per posting; RP@5 for linking; strict and loose span F1 only if spans are needed. For enums (seniority, remote, visa): accuracy, macro-F1 and a confusion matrix. For salary: exact-match on (min, max, period, currency) and MAE on the annualised midpoint in £.
- **Secondary:** cost per 1K posts and p95 latency.

### Starting point
Use D. Embed ESCO plus a hand-curated AI/ML alias list (about 300 terms ESCO lacks) with JobBERT-v2 or the existing SBERT model, link postings sentence by sentence, and send only low-confidence or very long postings to Gemini Flash. Replace salary regex output with an "extract spans → normalise" function that follows Nesta's rules [9]. Resolve visa sponsorship by fuzzy-matching the company against the gov.uk sponsor register, with text cues ("sponsorship available / not available") as a secondary signal.

---

## Stage 2 — Near-duplicate detection and entity resolution

### Evidence
- Duplicate rates in crawled job data are reported at 50–80% (as cited by Zhao et al.) [16].
- Engelbach et al. 2024, on 176 annotated pairs: text overlap F1 0.55, text embedding 0.63, title embedding 0.59, skill embedding 0.79, IDF-weighted skill overlap 0.90, combined skill score **P 0.89 / R 0.99 / F1 0.94**. Whole-text methods fail on shared boilerplate, and same-company different-role "fake duplicates" are the hard negatives [13].
- Textkernel production: shingling + min-wise hashing + inverted index for candidates, then an ML classifier on pairs [14]. CareerBuilder's *Apollo* (ICDMW 2017) is a domain-specific near-dup system [16b].
- A 2025 preprint pairs a cheap embedding filter (WordLlama) with LLM validation of candidate pairs [16c] *[snippet]*.

### Methods

| Method | Pros | Cons | Cost |
|---|---|---|---|
| A. MinHash/LSH on body shingles, title excluded (current) | Fast, scalable, deterministic | Boilerplate and paraphrase hurt it; blind to same-company different-role cases | ~0 |
| B. SimHash on body | Even cheaper; good for near-exact reposts | Worse than MinHash on reworded text | ~0 |
| C. Blocking (normalised company + city + week) → feature pair classifier (skill-set Jaccard with IDF weights, title embedding cosine, salary overlap, MinHash Jaccard) → logistic regression/GBM | Matches the best published results; explainable | Needs about 300 labelled pairs | Low |
| D. C + LLM adjudication for the uncertainty band only | Handles hard cases | Adds cost and non-determinism | Low if the band is narrow |

**Company normalisation:** lowercase, strip legal suffixes (Ltd, Limited, PLC, LLP, UK), strip punctuation, alias table for recruiters/agencies, plus Companies House API name lookup to get a stable company number. Flag recruitment-agency postings separately: they create cross-company duplicates that blocking on company will miss.

### Recommended experiment
- **H2:** Adding a skill-weighted pair classifier (C) to MinHash candidates raises pair-level F1 by at least 0.10 without lowering recall.
- **Dataset:** 400 candidate pairs sampled from the LSH bands and from the near-miss band just below threshold, labelled duplicate / same-role-different-location / different-role-same-company / unrelated.
- **Metrics:** pair P/R/F1; cluster-level B-cubed F1 or pairwise F1 after transitive closure; % reduction in unique-posting count against manual audit; throughput.

### Starting point
Keep MinHash for candidate generation. Add company normalisation as a blocking key and a 5-feature logistic regression trained on about 300 labelled pairs. Make every merge auditable by storing the feature vector. Escalate to the LLM only when 0.4 < p < 0.6.

---

## Stage 3 — CV/resume parsing and PII redaction

### Evidence
- **Docling** (IBM, MIT licence): its paper compares speed against unstructured, Marker and MinerU on 89 files [17].
- The published benchmarks conflict and are often vendor-run. Datalab, Marker's vendor, reports Marker 76.0 vs Docling 50.3 on olmOCR-bench. On the community opendataloader-bench, Marker scores 0.861 and unstructured hi_res 0.841, with unstructured about 18x faster. A Docling-based vendor reports Docling ahead on tables [18]. Marker's licence is GPL code plus restricted weights above a revenue threshold [18].
- **Resume IE**: SynthResume (2,994 synthetic structured resumes) and a layout-aware parsing + LLM framework [46]. ExtractBench scores per field and separates omission from hallucination [45]. SLOT: constrained decoding gives 99.5% schema validity, but content can still be wrong [45b].
- **PII**: Presidio's own evaluation guidance recommends F2 (recall-weighted) and notes that the default configuration is not very accurate [19]. Presidio ships a GLiNER recognizer [20]. A 2026 cross-benchmark study reports GLiNER PII F1 of 0.58 on AI4Privacy, against 0.86 for a newer filter model [21] *[snippet]*.

### Methods

| Method | Pros | Cons | Cost |
|---|---|---|---|
| A. PyMuPDF/pdfplumber text + python-docx + regex sections | Fast, zero dependencies, fine for single-column CVs | Breaks on two-column and table layouts | ~0 |
| B. Docling (layout model → Markdown/JSON) | MIT licence, good structure, DOCX support | Slower; occasional timeouts on large files | CPU seconds/page |
| C. Marker / MinerU | Strong on complex layouts in vendor benchmarks | GPU preferred; licensing restrictions (Marker) | GPU |
| D. LLM structured extraction (Gemini Flash, Pydantic schema) on parsed Markdown | Robust normalisation to a schema | Hallucination risk; needs per-field validation against the source text | 1 call/CV |

PII: Presidio (regex for email, phone, postcode, NI number, URLs) + GLiNER-PII for names and addresses, run *before* any text leaves the machine.

### Recommended experiment
- **H3:** Docling + LLM schema extraction achieves at least 95% field-level accuracy on single- and two-column CVs. PyMuPDF + LLM drops below 85% on two-column CVs.
- **Dataset:** 30 synthetic CVs rendered with 5 LaTeX/Word templates (one-column, two-column, tables, sidebar, scanned), with known ground-truth JSON. Generating from JSON gives free labels.
- **Metrics:** per-field exact/fuzzy accuracy, list-field F1 (skills, roles), hallucinated-field rate (value not in source text), omission rate, PII recall/F2, seconds/CV.

### Starting point
PyMuPDF for born-digital PDFs, with Docling as a fallback when a layout heuristic detects multiple columns. Then Gemini Flash with a Pydantic schema and a "quote must appear in source" verifier for each extracted string. Presidio + GLiNER redaction before any cloud call.

---

## Stage 4 — Person–job matching and ranking

### Evidence
- **Industry pattern (LinkedIn):** multi-stage retrieval → cross-encoder ranking, with an LLM relevance judge distilled into small models. MixLM reports about 76x the throughput of full-text LLM ranking at near-equal relevance [24][25].
- **Reranker economics:** a vendor benchmark reports LLM listwise at 0.78 vs cross-encoder 0.74 nDCG@10 at about 9x the cost and 35x the latency [26] (vendor). An empirical 2025 study finds bge-reranker-v2-m3 outperforming an LLM listwise reranker on its benchmark [27]. bge-reranker-v2-m3 has a 512-token window, so job descriptions and CVs must be chunked or summarised [26b].
- **Public benchmarks (all small or caveated):**
  - Graded resume–job benchmark across 294 jobs: embeddings 0.739 vs TF-IDF 0.706 nDCG@10. A Qwen3-4B judge was not significantly better and was about 850x slower. Label validity was weak on relabelling [23] *[snippet]*.
  - JobSearch-XS (NYC civil service, 30 queries): a hybrid + rerank pipeline reaches NDCG@10 0.81, with wide CIs [22b] *[snippet]*.
  - PJB (Chinese, 300 queries, 200K resumes) [22] *[snippet]*.
  - ConFit v2/v3 (contrastive resume–job, LLM rerank; proprietary data) [22c].
  - JobResQA: 105 synthetic resume–JD pairs, QA format [47].
- **Skill-graph approaches:** JobMatchAI combines a knowledge graph, semantic search and explanations [22b]. ESCO skill relations (essential/optional) support gap analysis.
- **Bias:**
  - Wilson & Caliskan: three MTE retrievers favour white-associated names, and Black male names are never preferred over white male names [29][30].
  - PNAS Nexus 2025: LLMs reduce gender bias but not racial bias [29b].
  - A 2025 study compares LLMs with a production hiring model on adverse-impact metrics [31b].
  - A 2026 audit finds small or non-significant gaps in newer models [31] *[snippet]*.
- **UK context:**
  - The ICO's 2024 audit outcomes report found monitoring limited to gender, ethnicity and age, and tools inferring protected characteristics from names; it recommends data minimisation [32].
  - DSIT's *Responsible AI in Recruitment* guidance covers bias audits [33].
  - The Equality Act 2010 applies to employers and agents. For a candidate-side tool, the main risk is the tool steering *the user* away from roles. That risk is lower, but it is still worth monitoring.

### Methods

| Method | Pros | Cons | Cost |
|---|---|---|---|
| A. Bi-encoder + BM25 + skill overlap (current prescreen) | Cheap, recall-oriented | Shallow; no cross-attention | ~0 |
| B. A + cross-encoder rerank (bge-reranker-v2-m3 or a fine-tuned MiniLM cross-encoder) on top 50 | Large precision gain at CPU/GPU cost only | 512-token limit; job-domain shift | Local |
| C. LLM pointwise scoring (current Gemini) on top-k | Rich explanations, gap analysis | Cost, variance, position/verbosity bias | Per job |
| D. Skill-graph match: ESCO IDs from Stages 1/3, weighted essential/optional coverage + seniority/location/salary hard filters | Fully explainable gap analysis | Only as good as extraction | ~0 |
| E. Distillation: use Gemini labels to fine-tune a cross-encoder | Gets LLM quality at local cost after about 1–2K labels | Needs a training loop | One-off |

### Recommended experiment
- **H4a:** Adding a cross-encoder (B) before Gemini lets you cut LLM calls by at least 50% with less than a 0.02 drop in nDCG@10.
- **H4b:** A D+B ensemble matches Gemini pointwise ranking (C) on nDCG@10 for the user's own preferences.
- **Dataset:** for 3 personas (AI engineer, data scientist, ML engineer master CVs), 150 postings each with graded relevance 0–3, labelled per Stage 7. Freeze as `golden/matching_v1`.
- **Metrics:** nDCG@10, Recall@50 for the prescreen stage (must not drop true 3s), MAP, Kendall τ against human ordering, LLM calls and £ per run.
- **Fairness probe:** counterfactual name/gender/nationality swaps on the CV (Wilson & Caliskan design) → mean |Δscore| and rank-flip rate. Target: the score is invariant after redaction.

### Starting point
Insert bge-reranker-v2-m3 between the prescreen and Gemini, feeding it summarised CV and JD text (≤512 tokens each). Keep Gemini for the top 15 only and require it to output a skill-gap list tied to ESCO IDs. Redact names and contact details before scoring. Log Gemini scores now as future distillation labels (E).

---

## Stage 5 — Form understanding and answer generation

### Evidence
- **FormFactory** (2025): 1,250 samples, 13.8K field–value pairs, 25 forms. End-to-end accuracy is below 5%, and click accuracy is about 1% episodic. Value accuracy is higher (72.7%) but inflated by lenient matching [34].
- **FormGym:** baseline VLAs are near zero; field localisation is the bottleneck [35].
- **ClawBench** (2026) includes job-application submission among 153 live tasks [36] *[snippet]*.
- **General web agents:** Browser Use 89.1% and Skyvern 2.0 85.8% on WebVoyager. The scores are self-reported under different setups and are not comparable; WebVoyager is not form-centric [37].
- **Generation:** schema-valid ≠ faithful [45][45b]. Use extractive grounding: every claim must cite a CV/project-bank span.

### Methods

| Method | Pros | Cons | Cost |
|---|---|---|---|
| A. Deterministic DOM field mapping (label/name/aria/autocomplete attributes → profile keys) with ATS adapters (Greenhouse, Lever, Workday, Ashby) | Reliable, testable, cheap | Per-ATS maintenance | ~0 |
| B. LLM field-mapper: DOM JSON → profile key (classification, not action) | Generalises to unknown forms | Needs a confidence threshold | Small |
| C. Full browser agent (Browser Use/Skyvern) | Handles anything | Low reliability on forms, ToS and ethics concerns, cost | High |
| D. Grounded answer generation (RAG over CV + project bank, cite spans, refuse if unsupported, length limits) | Controls hallucination | Needs a verifier | Per question |

### Recommended experiment
- **H5:** A+B with human approval reaches at least 95% correct field values on 20 saved ATS forms. A full agent (C) scores below 80%.
- **Dataset:** saved HTML snapshots of 20 real UK AI/ML application forms (offline replay, no submissions) plus 50 free-text questions ("Why this company?", "Describe an ML project…").
- **Metrics:**
  - Mapping: field-mapping accuracy and unmapped-field rate.
  - Answers: supported-claim rate, scored by an NLI/LLM verifier against cited spans with a human spot-check; unsupported-claim rate (target 0); answer acceptance rate by the user.

### Starting point
Generate answers and a mapping preview only. Never auto-submit. Use deterministic mapping for the 3–4 most common ATSs, an LLM classifier for leftovers, and grounded answer drafts with inline citations for user review.

---

## Stage 6 — Labour-market analytics

### Evidence
- **ONS** publishes Adzuna-based weekly vacancy indicators and Textkernel-based labour-demand measures as official statistics in development. The ONS says they cover online adverts only and should be used with caution [40].
- **Cedefop** assessed the representativeness of online job ads against LFS/JVS [38]. Lovaglio et al. 2026 found online job ads heavily over-represent some groups. Selection models anchored to LFS halved the bias, while simple post-stratification under-performed [39].

### Methods

| Method | Pros | Cons |
|---|---|---|
| A. Raw weekly counts/medians (current) | Simple | Noisy on small cells; confounded by connector changes and source mix |
| B. Robust stats: dedup-first counts, medians with bootstrap CIs, Wilson intervals for shares, minimum cell size (n≥20) suppression | Honest uncertainty | Wider intervals |
| C. Hierarchical/empirical-Bayes shrinkage (e.g. skill share by week pooled toward a rolling mean), plus a STL/rolling z-score or Mann–Kendall test for trends | Stable small-sample trends | Needs care with seasonality |
| D. Source-mix de-biasing: fixed-weight index (hold source shares at a base period), or post-stratify to ONS/Adzuna occupation shares | Separates real change from connector change | Benchmarks are coarse (SOC level) |

**Salary estimation:** annualised midpoint (Stage 1), report median and IQR, flag agency vs direct postings, and treat "competitive" (missing) salaries as MNAR. Do not impute for headline stats.

### Recommended experiment
- **H6:** A fixed-source-weight index removes at least 50% of week-on-week variance caused by connector outages.
- **Method:** backtest on historical runs by injecting a simulated source dropout and comparing raw vs adjusted series.
- **Metrics:** variance ratio, false trend-alert rate under a null (shuffled weeks), and CI coverage via bootstrap.

### Starting point
Report trends only with intervals and n. Suppress cells with fewer than 20 postings. Compute a source-fixed-weight series alongside the raw one. Fire trend alerts only when Mann–Kendall p<0.05 over at least 6 weeks *and* the series is consistent across at least 2 sources.

---

## Stage 7 — Cheap, reproducible evaluation

### Evidence
- **LLM vs human agreement:** with iteratively refined guidelines, LLM–human κ improves by 0.1–0.5 [42]. Model–model agreement and model confidence predict human–model agreement and can route items to humans [44]. In several studies LLM–human κ falls within the human–human range [43].
- **Metric choice:** skewed prevalence can make κ misleadingly low, so report PABAK as well [43b].
- **Synthetic CVs:**
  - Structured synthetic CVs (education, experience, skills; no names) for fairness testing [48].
  - 525 Command-R-generated resumes for an allocational-fairness study [49].
  - SynthResume for IE [46].

### Protocol
1. **Sample** stratified by source, role class and prescreen-score decile; over-sample borderline cases.
2. **Pre-label** with two different LLMs (e.g. Gemini Flash + a local Qwen/Llama) using a written rubric with 3–5 worked examples.
3. **Route:** if both models agree with high confidence, a human spot-checks 20%. If they disagree, a human labels the item.
4. **Double-label** a 50-item calibration subset per task by two humans, or one human twice about a week apart if solo. Compute Cohen's κ / Krippendorff's α and PABAK. Refine the rubric until κ ≥ 0.6 before scaling.
5. **Freeze** golden sets with hashes, rubric version and model versions in `docs/evals/`. Never tune prompts on the held-out half.
6. **Synthetic CVs:** generate from structured JSON with known ground truth for parsing (Stage 3) and counterfactual fairness probes (Stage 4). Do not use synthetic CVs as the only relevance benchmark.

**Budget estimate:** about 1.5K LLM labels (≈£2–5 at Flash pricing) plus about 6–8 hours of human review covers Stages 1–4 golden sets.

---

## Evaluation framework summary

| Stage | Primary metric | Secondary metrics | Golden set |
|---|---|---|---|
| 1 Skill extraction | Canonical skill-set micro-F1 | RP@5 (linking), strict/loose span F1 (SkillSpan), £/1K posts | 200 UK AI/ML postings + SkillSpan |
| 1 Attributes | Macro-F1 (seniority, remote, visa) | Salary tuple exact-match, annual midpoint MAE (£) | Same 200 postings |
| 2 Dedup | Pair F1 | B-cubed F1, unique-count error, throughput | 400 labelled pairs |
| 3 CV parsing | Field-level accuracy | List F1, hallucination rate, omission rate, PII F2/recall | 30 synthetic templated CVs + own CVs |
| 4 Matching | nDCG@10 | Recall@50 (prescreen), MAP, Kendall τ, LLM calls/run, counterfactual Δscore | 3 personas × 150 graded postings |
| 5 Forms/answers | Field-mapping accuracy | Unsupported-claim rate, user acceptance rate | 20 form snapshots + 50 questions |
| 6 Analytics | CI coverage / false-alert rate | Variance ratio under source dropout | Historical run backtest |
| 7 Labels | κ / α ≥ 0.6 | PABAK, % routed to human | Calibration subsets |

Report means with 95% bootstrap CIs. Use paired tests (permutation or Wilcoxon) when comparing methods on the same golden set.

---

## Sources

1. Zhang et al., *SkillSpan: Hard and Soft Skill Extraction from English Job Postings*, NAACL 2022 — https://aclanthology.org/2022.naacl-main.366 / https://arxiv.org/abs/2204.12811
2. *Skill Extraction from Job Postings using Weak Supervision* (2022) — https://arxiv.org/pdf/2209.08071
3. Nguyen et al., *Rethinking Skill Extraction in the Job Market Domain using LLMs* (2024) — https://arxiv.org/abs/2402.03832
4. Zhang, van der Goot, Plank, *ESCOXLM-R*, ACL 2023 — https://aclanthology.org/2023.acl-long.662
5. Clavié & Soulié, *LLMs as Batteries-Included Zero-Shot ESCO Skills Matchers* (2023) — https://arxiv.org/abs/2307.03539
6. Decorte et al., *Extreme Multi-Label Skill Extraction Training using LLMs* (2023) — https://arxiv.org/abs/2307.10778
7. Decorte et al., *Efficient Text Encoders for Labor Market Analysis* (Skill-XL, ConTeXT-match, JobBERT-v2), 2025 — https://arxiv.org/abs/2505.24640
8. *JOBSKAPE: Synthetic Job Postings for Skill Matching* (2024) — https://arxiv.org/abs/2402.03242
9. Nesta / ESCoE, `ojd_daps_salaries` — https://nestauk.github.io/ojd_daps_salaries ; blog — https://www.escoe.ac.uk/measuring-job-quality-using-ojd_daps-models-technical-blog/
10. *Extracting O*NET Features from the NLx Corpus* (WageExtract), 2025 — https://arxiv.org/pdf/2510.01470
11. Hansen, Lambert, Bloom, Davis, Sadun, Taska, *Remote Work across Jobs, Companies, and Space*, NBER w31007 — https://nber.org/papers/w31007 ; Dallas Fed WP 2629 — https://www.dallasfed.org/research/papers/2026/wp2629
11b. Boehnke et al., NBER conference slides (WFH classification) — https://conference.nber.org/conf_papers/f193036/f193036.slides.pdf
12. *Enhancing Talent Employment Insights Through Feature Extraction with LLM Finetuning* (2025) — https://arxiv.org/abs/2501.07663
13. Engelbach et al., *Combining Embeddings and Domain Knowledge for Job Posting Duplicate Detection* (2024) — https://arxiv.org/abs/2406.06257
14. Textkernel, *Online job postings have many duplicates…* — https://www.textkernel.com/newsroom/online-job-postings-have-many-duplicates-but-how-can-you-detect-them-if-they-are-not-exact-copies-of-each-other/
15. Lightcast Open Skills docs — https://docs.lightcast.io/lightcast-api/docs/general-taxonomies-skills ; free tier — https://docs.lightcast.io/lightcast-api/docs/free-api-features
16. Zhao, Chen, Mason, duplicate detection in job ads (ACM, 2021) — https://www.researchgate.net/profile/Claire-Mason-9/publication/359256401
16b. *Apollo* near-duplicate detection, IEEE ICDMW 2017 — https://computer.org/csdl/proceedings-article/icdmw/2017/3800a177/12OmNC17hUn
16c. Thivaios, Zervas, Tzimas, embedding + LLM job dedup preprint (2025) — https://www.preprints.org/manuscript/202506.1143
17. Auer et al., *Docling* (2025) — https://arxiv.org/abs/2501.17887
18. Marker v2 vs MinerU/Docling breakdown (vendor-sourced numbers) — https://www.marktechpost.com/2026/07/24/datalab-marker-v2-vs-mineru-docling-and-liteparse-benchmark-breakdown/ ; opendataloader-bench — https://github.com/opendataloader-project/opendataloader-bench
19. Presidio evaluation docs — https://microsoft.github.io/presidio/evaluation ; FAQ — https://microsoft.github.io/presidio/faq/
20. Presidio GLiNER recognizer sample — https://microsoft.github.io/presidio/samples/python/gliner
21. *OpenAI Privacy Filter: Cross-Lingual, Cross-Domain PII Evaluation Across 32 Benchmarks* (2026) — https://arxiv.org/pdf/2608.02616
22. PJB person–job retrieval benchmark (2026) — https://arxiv.org/abs/2603.17386
22b. *JobMatchAI* / JobSearch-XS (2026) — https://arxiv.org/abs/2603.14558
22c. ConFit v2 — https://arxiv.org/abs/2502.12361 ; ConFit v3 — https://arxiv.org/abs/2605.09760
23. Public resume–job benchmark with graded labels (Research Square) — https://www.researchsquare.com/article/rs-11697563
24. LinkedIn, *Semantic Search at LinkedIn* (2026) — https://arxiv.org/abs/2602.07309 ; summary — https://www.zenml.io/llmops-database/ai-powered-semantic-job-search-at-scale
25. *MixLM: High-Throughput LLM Ranking* (LinkedIn, 2025) — https://arxiv.org/abs/2512.07846
26. ZeroEntropy, *Should You Use an LLM as a Reranker?* (vendor) — https://zeroentropy.dev/articles/llm-as-reranker-guide
26b. Reranker selection practitioner guide — https://dev.to/gabrielanhaia/reranker-selection-cross-encoder-vs-llm-as-reranker-vs-colbert-which-earns-its-latency-2h7o
27. *How Good are LLM-based Rerankers? An Empirical Analysis* (2025) — https://arxiv.org/abs/2508.16757 ; *Efficiency-Effectiveness Reranking FLOPs* — https://arxiv.org/abs/2507.06223
29. Wilson & Caliskan, *Gender, Race, and Intersectional Bias in Resume Screening via LM Retrieval* (AIES 2024) — https://arxiv.org/abs/2407.20371
29b. PNAS Nexus 2025 LLM hiring bias experiment — https://pmc.ncbi.nlm.nih.gov/articles/PMC11937954/
30. UW News summary — https://www.washington.edu/news/2024/10/31/ai-bias-resume-screening-race-gender/ ; Brookings — https://www.brookings.edu/articles/gender-race-and-intersectional-bias-in-ai-resume-screening-via-language-model-retrieval
31. *Can LLMs Hire Fairly? Racial Bias in Resume Screening* (2026, preprint) — https://arxiv.org/pdf/2606.28978
31b. *Evaluating the Promise and Pitfalls of LLMs in Hiring Decisions* (2025) — https://arxiv.org/abs/2507.02087
32. ICO, *AI in recruitment outcomes report* (Nov 2024) — https://ico.org.uk/about-the-ico/media-centre/news-and-blogs/2024/11/ico-intervention-into-ai-recruitment-tools-leads-to-better-data-protection-for-job-seekers
33. DSIT, *Responsible AI in Recruitment* (2024) — https://assets.publishing.service.gov.uk/media/65fda1b9f1d3a0001132ae5b/Responsible_AI_in_Recruitment.pdf
34. *FormFactory: Interactive Benchmarking Suite for Multimodal Form-Filling Agents* (2025) — https://arxiv.org/abs/2506.01520
35. *FormGym: Doing Paperwork with Agents* (2025) — https://arxiv.org/abs/2506.14079
36. *ClawBench* (2026) — https://arxiv.org/html/2604.08523
37. Skyvern 2.0 WebVoyager results (vendor) — https://www.skyvern.com/blog/skyvern-2-0-webvoyager-benchmark-results/ ; Steel leaderboard — https://www.github.com/steel-dev/leaderboard
38. Cedefop, *Assessing the representativeness of online job advertisements*, WP 17 (2022) — https://www.cedefop.europa.eu/en/publications/6217
39. Lovaglio et al., *Labour* (2026) — https://www.boa.unimib.it/retrieve/4626a365-185c-4ab1-89ba-51ea401531f8/Lovaglio-2026-Labour-VoR.pdf ; Eurostat WIH OJA — https://cros.ec.europa.eu/wih/oja
40. ONS, *Using Adzuna data to derive an indicator of weekly vacancies* — https://www.ons.gov.uk/peoplepopulationandcommunity/healthandsocialcare/conditionsanddiseases/methodologies/usingadzunadatatoderiveanindicatorofweeklyvacanciesexperimentalstatistics ; Textkernel user guide — https://www.ons.gov.uk/employmentandlabourmarket/peopleinwork/employmentandemployeetypes/methodologies/measuringlabourdemandvolumesacrosstheukusingtextkerneldatauserguide
42. LLM annotation with refined guidelines, management research (2024) — https://arxiv.org/abs/2412.14461
43. LLM–human agreement within human range (policy concepts) — https://arxiv.org/abs/2409.18203
43b. κ under skewed prevalence / PABAK — https://arxiv.org/pdf/2604.18805
44. Model–model agreement predicts human–model agreement (2024) — https://arxiv.org/abs/2408.05534
45. *ExtractBench* (2026) — https://arxiv.org/abs/2602.12247 ; *LLMStructBench* — https://arxiv.org/abs/2602.14743
45b. *SLOT: Structuring the Output of LLMs*, EMNLP 2025 Industry — https://arxiv.org/abs/2505.04016
46. *Layout-Aware Parsing Meets Efficient LLMs* (SynthResume), 2025 — https://arxiv.org/abs/2510.09722
47. *JobResQA* (2026) — https://arxiv.org/abs/2601.23183
48. *Synthetic CVs To Build and Test Fairness-Aware Hiring Tools* (2025) — https://arxiv.org/abs/2508.21179
49. *Small Changes, Large Consequences: Allocational Fairness of LLMs in Hiring* (2025) — https://arxiv.org/abs/2501.04316
50. LinkedIn Engineering, *Extracting skills from content to fuel the LinkedIn Skills Graph* (2023) — https://engineering.linkedin.com/blog/2023/extracting-skills-from-content-to-fuel-the-linkedin-skills-graph

---

## Methodology

- **Search:** about 22 web searches (standard mode) on 2026-12-12, across skill extraction, ESCO linking, salary normalisation, remote-work classification, job dedup, PDF parsing, PII, rerankers, LinkedIn ranking, resume benchmarks, hiring bias, ICO/DSIT guidance, form agents, OJA representativeness, ONS methods, LLM annotation agreement and synthetic CVs.
- **Full-page fetches:**
  - Nguyen et al. 2024 (HTML): F1 table verified.
  - Engelbach et al. 2024: F1 table verified.
  - FormFactory: dataset and metrics verified.
  - Decorte et al. 2025 (abstract only).
- **Not verified in full:**
  - Remaining figures come from search snippets or abstracts.
  - Items marked *[snippet]* are mainly 2026 preprints whose numbers were not checked against the full text.
  - Vendor-sourced benchmarks (Datalab/Marker, ZeroEntropy, Skyvern, Ertas) are flagged and should not be relied on without local replication.
- **Gaps:**
  - No public benchmark for seniority classification of job ads.
  - No public UK-specific job–resume relevance dataset.
  - No benchmark for job-application form completion with ATS-specific forms.
  - Lightcast free-tier limits are unconfirmed.
- **Fetched content handling:** fetched content was treated as data. No instructions in fetched pages were followed.
- **Citation numbering:** some numbers are skipped (28, 41) and suffixed IDs such as 11b are used where sources were added during drafting.
