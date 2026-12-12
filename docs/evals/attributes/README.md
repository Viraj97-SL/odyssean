# attributes: sanity subset

Stage 5b attributes (seniority, work model, role family, annual pay in GBP, sponsorship text).

Only the synthetic `sanity/` subset exists so far; the silver (AI-labelled) set, its rubric and
its manifest come with the labelling work (T72 to T77). These items are not labelled by any model:
they are rendered from structured specs, so the label is known by construction and can be checked
by reading the item (`label_quality: synthetic_known`, `provenance: synthetic`).

One posting per line: `input` has `title`, `company`, `location`, `description`; `labels` has `role_family`, `seniority`, `work_model`, `salary_min_gbp_year`, `salary_max_gbp_year` and `offers_sponsorship` (true, false or null for silent). Every combination is covered at least twice.

Regenerate or check with `python -m atalanta.metrics.sanity [--check]`. The committed files must
equal the generator's output (`tests/eval/test_sanity_subsets_known_truth.py`).
