# EXP-001: Baseline of the v0.x-equivalent pipeline on every stage metric
| Field | Value |
|---|---|
| Status | Running (partial: sanity-subset results only; the silver sets are not frozen yet, see Results) |
| Stage | all stages (discover to store) |
| Date | 2026-12-12 |
| Related | SPEC-001 FR-34, FR-35; PLAN-001 T74, T75, T76, T77; EXP-016 (labelling agreement); R-04 |

## Question
What does the rule-based, no-LLM pipeline score on each stage metric today, so that later experiments (EXP-002 to EXP-005) have a number to beat?

## Hypothesis
Pre-registered expectations, before looking at any silver set. (1) The dedup rule over-merges "same role, other city" postings, because its shingles cover the company plus the first 200 description characters, where only the city differs. (2) Skill extraction can read an employer's name as a skill ("Snowflake Analytics Ltd is hiring" yields Snowflake) because postings name the employer in the description. (3) On the synthetic sanity subset, enrichment will score near 1.0 because that subset was written to pass the rules; this checks the plumbing and is not a quality claim.

## Baseline (current method + its measured score)
The method is the baseline itself: `exact_merges` then `fuzzy_merges` (MinHash, 128 permutations, 4-word shingles, Jaccard 0.85, 200 description characters), `enrich_job` rules `rules-1` (role family, seniority, work model, salary, sponsorship, skills lexicon), and the normalise and replay path. No LLM call is made (FR-47): cost is USD 0.

## Candidates
None. This experiment measures one configuration.

## Dataset (snapshot id/path, size, how labelled, licence)
All three sets are the synthetic sanity subsets under `docs/evals/*/sanity/` (label quality `synthetic_known`, ground truth known by construction, no model labelled them). They are not silver and not real postings.

| Set | Items | Snapshot id |
|---|---|---|
| sanity:attributes | 28 | `sha256:0863de4ac8aa04e9107ba65f717b10f70e62f2470cfa57a1b934ceaef1d768c9` |
| sanity:dedup | 24 | `sha256:271f7b875f5b9e04b9cd17c998408a01bf4e2634abab93764c8ff0f827e01da7` |
| sanity:skills | 20 | `sha256:80582ff72ddfb1f783380613cbcd92b9208fc4a2d3954c485b31edf4b15561a4` |

Silver sets v0 (stages normalise, dedup, attributes, skills; 150, 400, 200, 200 items) were NOT frozen for this run. See "Silver status" below.

## Metrics and decision rule (fixed before running)
The 12 FR-34 metrics of `atalanta metrics baseline`. Thresholds in TEST_STRATEGY section 5 are provisional until this baseline exists; this experiment sets no pass/fail rule, it records numbers. A finding counts when it is reproducible from the committed sanity items. Claims "vs silver labels" need a frozen silver set and are not made here.

## Method / reproduction command (seed, config, versions)
```
uv run atalanta metrics baseline --golden docs/evals --seed 0 --out <dir>
```
Seed 0. Code commit `d8f6680` plus the T76/T77 branch (the T76 changes do not touch any rule), `uv.lock` sha256 prefix `9557228239d8718c`, Python 3.13.9, Windows 11. Config hash `f10295792f3203c751b760700a2fb3aa8f70530b95f029a3f879d57701a11adf`, enrichment version `rules-1`. The command was run twice into two folders and the report fingerprints were identical (timing metrics are flagged volatile and left out of the fingerprint).

## Results (raw table + cost + latency)
| Id | Metric | Value | 95% CI | n | Dataset |
|---|---|---|---|---|---|
| s1.coverage | Source coverage (replay of the sanity attribute postings) | 1.000 | | 28 | replay |
| s2.fetch_success | Fetch success | no data | | | no canary history yet |
| s2.freshness_lag_hours | Freshness lag | no data | | | no canary history yet |
| s2.cost_per_1k | LLM cost per 1k jobs | USD 0 | | 28 | replay |
| s3.schema_valid | Schema-valid postings | 0.875 | | 32 | replay (4 malformed injected on purpose) |
| s3.completeness | Field completeness, mean | 0.636 | | 28 | replay |
| s4.pair_f1 | Dedup pairwise F1 | 0.857 | [0.720, 0.970] | 24 | sanity |
| s4.bcubed_f1 | Dedup B-cubed F1 | 0.957 | | 48 | sanity |
| s5.field_f1 | Enrichment macro-F1, mean | 1.000 | [1.000, 1.000] | 28 | sanity |
| s5.salary_mae | Annual salary midpoint MAE | GBP 0 | | 28 | sanity |
| s6.reprocess_seconds | Reprocess time | 0.76 s (volatile) | | 28 | replay |
| s6.query_p95_ms | Query p95 | 1.2 ms (volatile) | | 80 | replay |

Detail: dedup precision 0.75, recall 1.0, B-cubed precision 0.917, unique-count error -0.111. Skills micro-F1 0.947 as extracted and 0.947 after cutting the employer name; employer-leak count 0 on the sanity skills set. Completeness is low because the replay postings carry no salary, posted_at or apply_url (0.0 each). Latency is on the author's laptop, so it is a relative figure only.

### Silver status (T76) and the key problem
The silver sets could not be frozen in this run. The only LLM key available is the maintainer's Gemini key in the legacy project `.env`. The Gemini API rejected it on the first call (`400 API_KEY_INVALID`, "API key not valid"), also when the line was read with CR characters stripped and with the expected `AIza` prefix and 39-character length. So no label was bought, no spend occurred (USD 0.00), and no kappa or PABAK exists. Nothing in this document is "vs silver labels".

What is ready for a rerun with a valid key: `python -m atalanta.metrics.silver_run --stage <dedup|attributes|skills|normalise> --max-usd N`, with rubrics v1, seeded synthetic inputs (150 normalise, 400 dedup pairs, 200 attributes and 200 skills postings), per-task agreement, and the rule that a stage is frozen only if every task reaches kappa 0.6. The labellers are gemini-2.5-flash (family `gemini`) and gemma-3-27b-it (family `gemma`, an open-weights family served by the same API), adjudicator gemini-2.5-pro. Caveat to carry into every silver result: both labellers come from one vendor and the adjudicator shares a family with one labeller, so correlated errors are possible and kappa overstates independence. Model ids and Gemma availability on the key must be checked first (the key could not list models).

## Analysis (incl. failure cases)
1. Dedup over-merges the same role in a different city (precision 0.75). All four `same_role_other_city` pairs (`dedup-sanity-017` to `-020`) are merged: the shingles are built from company plus the first 200 description characters, and for a posting of this shape only the city name differs inside those 200 characters, (T74 reading: the 0.85 Jaccard threshold tolerates that small a difference). Three of the four duplicate rules and the other two distinct rules behave. Real-world cost: two real openings in two cities would collapse into one job and understate counts per city. Recorded as a negative result, not fixed here.
2. Employer-name skill leakage. `enrich_job` reads only title and description, so the employer field cannot inflate skills, but postings name their employer in the description and the lexicon then fires: `extract_skills("Snowflake Analytics Ltd is hiring in London. Our stack: Python and SQL.")` returns Snowflake, Python, SQL; "Databricks Ltd is hiring. Our stack: Python." returns Databricks and Python. On the committed sanity subset the leak count is 0 only because its invented company names are skill-free. The silver skills set built by `silver_inputs.py` includes skill-like employers (Snowflake Analytics, Databricks Partners, Spark Labs, Pandas Capital) and a rubric rule that a name inside an employer's name is "no", so the leak will show up as lost precision once labels exist.
3. Enrichment F1 1.0 and salary MAE 0 are a floor check on synthetic text written for the rules, not a quality estimate. They say nothing about real postings.
4. Completeness 0.636 and schema-valid 0.875 are properties of the replay input (missing optional fields, four injected malformed rows), not of the pipeline on real data.

## Decision
Keep the baseline as is. Do not set final thresholds from sanity numbers. Carry findings 1 and 2 forward as the first candidates for EXP-002 (dedup shingle scope or city feature) and an enrichment-version bump (mask the employer name before skill extraction). Do not mark this experiment Done until the silver sets are frozen and the baseline is rerun against them.

## Follow-ups
- Maintainer: supply a working Gemini key (or confirm which of the two models run on it), then run `silver_run` per stage with a spend cap (about USD 5 total) and rerun `atalanta metrics baseline` against the frozen sets; update this file and set Status to Done.
- Also run the sanity-accuracy pass for both labellers (`--sanity-answers`), and decide a sanity floor in the manifest (a follow-up from T75).
- Add a canary history file under `docs/evals/acquire/` once the connectors run for real, so stage 2 stops being `no data`.
- Open question 1: pricing constants in `silver_run.PRICES` are assumed list prices, to be re-checked before the spend cap is trusted.
