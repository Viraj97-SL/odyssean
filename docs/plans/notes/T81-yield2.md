# T81 yield, second measurement: with the oversize-board fix, Adzuna and Reed, and the dedup fix

Measured 2026-12-12 (ISO week 2026-W50), fresh SQLite, `ODYSSEAN_SNAPSHOT_USE=noncommercial`, migrate +
`employers seed` (47) + enable adzuna and reed + one `odyssean run` (1203 s, status degraded), then the
dedup fix (9a41ea5) merged and `process --from clean` re-run on the stored data. After the run an Adzuna
defect (below) was fixed and Adzuna re-ingested alone. API keys came from the maintainer's old env file
through a wrapper; no key value is written in the repo or notes.

## CHANGELOG line
Fixed: an employer board over the response-size cap is skipped and flagged (fetch incomplete, so its jobs are
never closed) instead of failing the whole source; Adzuna no longer sends `where=United Kingdom` (matched zero
jobs); the run summary and `source_status` now show per-source wall time.

## Yield per source (FIXED dedup; "pre" = old dedup, same data)
| source | raw | canonical (pre) | canonical | in W50 | UK | UK in W50 | AI/ML | AI/ML in W50 | wall time |
|---|---|---|---|---|---|---|---|---|---|
| adzuna | 678 | 625 | 625 | 568 | 529 | 474 | 136 | 93 | 65 s (re-ingest; first run 24 s, 0 results) |
| reed | 649 | 211 | 604 | 56 | 568 | 52 | 253 | 18 | 66 s |
| greenhouse (13 of 14 boards; anthropic skipped) | 4220 | 1485 | 3963 | 307 | 458 | 33 | 226 | 5 | 27 s |
| ashby (openai skipped) | 3008 | 276 | 2860 | 253 | 377 | 39 | 209 | 16 | 50 s |
| smartrecruiters | 833 | 708 | 775 | 135 | 172 | 33 | 25 | 4 | 849 s |
| lever | 309 | 7 | 293 | 3 | 38 | 0 | 2 | 0 | 2 s |
| personio | 63 | 53 | 62 | 8 | 5 | 1 | 1 | 1 | 0.2 s |
| hn_whos_hiring | 18 | 15 | 15 | 3 | 15 | 3 | 5 | 2 | 7 s |
| workable | 14 | 3 | 14 | 1 | 7 | 1 | 4 | 0 | 2 s |
| total | 9792 | 2758 (+625 adzuna) | 9211 | 1334 | 2169 | 636 | 861 | 139 | 1203 s run |

AI/ML = role_family in ai_engineer, ml_engineer, data_scientist, research. "Pre" is the same stored data
deduped by the old code (before the fix); Adzuna was not in that run. Previous measurement (T81-yield.md):
913 canonical, 158 in W50, 7 AI/ML in W50.

## Verdict
- Floor: 1334 canonical postings in W50 against 200 (UK only: 636). Cleared by a wide margin. Without
  Adzuna and Reed it is 710 (1334 - 568 - 56), so the board fix plus the dedup fix clear 200 on their
  own; Adzuna and Reed add the AI/ML and UK depth.
- AI/ML in the week: 139 (UK 108), against 7 before. Role-family cells with n>=20 in W50: 3 of 4
  (ai_engineer 67, ml_engineer 30, data_scientist 28; research 14). UK only: 3 of 4 (50, 25, 21; research
  12). Cross-cuts: role_family x seniority has 1 cell >=20 (ai_engineer/unknown 30) and role_family x
  work_model has 3 (all `unknown`): seniority and work model are mostly "unknown" for aggregator rows, so
  those cuts are still thin.
- 80% of W50 AI/ML (108 of 139 UK) comes from Adzuna and Reed, which are noncommercial-only
  (aggregate_noncommercial), so the weekly snapshot depends on the licence gate allowing them.

## Source health
- greenhouse: `degraded`, only `anthropic` skipped (response too large). It was FAILED before the fix; 13 of 14
  employers recovered (4220 postings). ashby: `degraded`, only `openai` skipped (3008 postings).
- Skipped boards are flagged as incomplete, so lifecycle closes nothing for those sources in that run. Note
  `mark_incomplete` is source-wide: one skipped board stops closure for all that source's boards.
- smartrecruiters is the runtime: 849 s of the 1203 s (detail fetches at 60/min), unchanged.
- Adzuna: the first run fetched 7 pages and 0 results. Cause (verified live): `where=United Kingdom` on the
  `gb` endpoint matches nothing (count 0), whereas no `where` returns 218 for "machine learning engineer".
  Fixed in `adzuna.py` with a test.
- Dedup collapse is now sane: 9785 jobs, 574 merged (6%), against 6353 merged before the fix.

## Query terms (not implemented)
Both connectors use the same 7 plain queries (`ROLE_FAMILY_QUERIES`): machine learning engineer, data
scientist, AI engineer, data engineer, research scientist machine learning, MLOps engineer, data analyst; at
most 3 pages x 50 per query (150), UK-wide, last 14 days (Adzuna). They are AI/ML-targeted but:
- Capped: Adzuna reports 218 for "machine learning engineer" alone; 150 are taken. Raise `max_pages` (Adzuna
  allows more) or split the query by region.
- `data engineer` and `data analyst` spend quota on non-AI/ML families (analyst 80, data_engineer 53 in W50,
  plus 1057 `other`); only 139 of 1334 are AI/ML. Add AI-specific terms and drop or cap the two.
- Suggested additions: "LLM engineer", "generative AI engineer", "applied scientist", "NLP engineer",
  "computer vision engineer", "machine learning scientist", "AI research engineer", "deep learning",
  "RAG", "prompt engineer"; for Reed use `keywords` with the same phrases and `locationName=London` as a
  second pass. Research is the only family below 20 (14).

## Deviations and follow-ups
- Oversize handling is skip-and-flag; no per-vendor cap added. Anthropic (greenhouse) and OpenAI (ashby)
  remain missing; a larger named per-vendor cap for just those list endpoints is worth a decision (ADR-lite).
- Skip is flagged per source, not per employer, in lifecycle: closure is withheld for the whole source.
  A per-employer incomplete flag would keep closing the other boards' jobs.
- The HEAD-check log noise on ashby/lever (defect 2 of T81-yield) is unchanged.
- Seniority and work_model are `unknown` for most aggregator postings; enrichment follow-up.
