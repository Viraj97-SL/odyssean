# Dedup over-merge fix (SPEC-001 T45, FR-17/FR-18)

CHANGELOG: Fixed fuzzy de-duplication merging different roles of one employer: company-wide boilerplate is removed before shingling, and two postings merge only if their titles (no conflicting seniority, shared words) and locations are compatible.

## Diagnosis (T81 yield DB, 3225 postings, 2312 merged)
Root cause: every posting of an ATS employer opens with the same company intro ("Why <Co>", "About Us", an
EEO or mission text). The shingles are company plus the first 200 description characters, so that intro
fills the whole window and Jaccard is 1.0 for unrelated roles. Merging is by company only, so nothing else
vetoed it. Description was never empty or truncated (0 of 3225 under 50 chars).
- Before: 125 multi-member clusters holding 2437 postings; 86 contain different titles, 61 different
  locations; every one has several distinct source ids. Largest clusters: 337 (Harvey, 208 distinct titles,
  23 locations), 325 (Legora), 300 (Palantir on Lever), 147, 130. 2239 of 2312 merges were `minhash_lsh`,
  73 `exact_key`.
- Only 73 merges are exact-key (FR-17) and are not touched.

## Fix (src/odyssean/dedup/fuzzy.py; the title is still excluded from the shingles)
1. Boilerplate stripping: per company, a shingle present in postings with >= 5 distinct titles
   (`boilerplate_min_titles`) is removed from the description before the 200-character prefix is cut.
   Reposts share a text but few titles, so they survive.
2. Post-LSH guards: title compatible (seniority words may not conflict when both titles have one, e.g. Senior vs Staff, New Grad
   vs Internship; the shorter title's words >= 50% found in the other, `title_min_overlap`) and location compatible (same measure,
   `location_min_overlap`, one role posted per city is not one duplicate; the T74 "same role, other city"
   finding). Empty title or location is no signal and does not block.
Regression: tests/unit/test_dedup_boilerplate.py (synthetic employer with 12 roles sharing an intro).

## Re-measure (dedup only, on a scratch copy of the DB; raw -> canonical)
| source | raw | before | after |
|---|---|---|---|
| ashby | 1991 | 126 | 1891 |
| lever | 309 | 7 | 294 |
| smartrecruiters | 833 | 709 | 775 |
| personio | 63 | 53 | 62 |
| workable | 14 | 3 | 14 |
| hn_whos_hiring | 15 | 15 | 15 |
| total | 3225 | 913 | 3051 |
Merges 2312 -> 174 (73 exact_key, 101 minhash_lsh). Multi-member clusters 125 -> 117, largest 9 (was 337).
Note: the yield note's canonical counts per week and the 200 floor change accordingly (about 3.4x more canonical
postings); re-measure T81 with this branch.

## Manual precision spot check (20 random merged pairs, seed 7, judged on title, location and text prefix)
- Before: about 1 of 20 plausible duplicates (roughly 5% precision).
- After: about 10 of 20 plausible (50%; n=20, so +-22 points). The 9 exact-key pairs (same company, title, city)
  were counted as true; the 10 doubtful ones are fuzzy merges of near-identical texts with a small title
  variant ("Legal Engineer (In-House)" vs "(Law Firm)", "AI Field Engineer - AI Natives" vs "- Enterprise",
  "Robotics Mechanical" vs "Senior Mechanical", "Product Engineer (Backend)" vs "(Full Stack)").
- A stricter variant (any seniority mismatch vetoes, title overlap 0.6) scored about 80% on the same kind of
  sample but broke the existing AC-19 fixture ("ML Engineer" vs "Senior Machine Learning Engineer, Search"),
  so it was not kept. Closing the remaining gap needs a spec decision on how reworded titles are allowed to
  differ (e.g. same-source merges requiring equal title words) and a golden set to tune it.

## Deviations (spec not edited)
- FR-18 compares "company plus the first 200 description characters"; now boilerplate is removed first, then the
  200 characters are taken, and title/location compatibility vetoes an LSH match. Four new settings
  (`ODYSSEAN_DEDUP_BOILERPLATE_MIN_TITLES`, `_TITLE_MIN_OVERLAP`, `_LOCATION_MIN_OVERLAP`; documented in .env.example).
  Title is still not in the shingles (the measured decision stands).
- Defaults (5, 0.5, 0.6) are tuned on one real run plus the synthetic set, not a frozen golden set; EXP-001 should
  re-measure pair precision/recall with them.

## Follow-ups
- Exact-key merges (same company, title, city) can still join separate requisitions; adding source id awareness
  needs a spec decision.
- Remaining false merges are near-identical texts with small title variants (partner or practice-area suffixes).
- Re-run `odyssean run`/T81 yield to refresh the weekly counts; `run_dedup` is the offline path used here.
