# dedup: sanity subset

Stage 4 dedup (pairs).

Only the synthetic `sanity/` subset exists so far; the silver (AI-labelled) set, its rubric and
its manifest come with the labelling work (T72 to T77). These items are not labelled by any model:
they are rendered from structured specs, so the label is known by construction and can be checked
by reading the item (`label_quality: synthetic_known`, `provenance: synthetic`).

One pair per line: `input.a` and `input.b` are postings; `labels.is_duplicate` is true when both have the same employer, role, seniority and city (a repost, a company-suffix change, a cross-board copy) and false when exactly one of those differs; `labels.construction` names the rule used.

Regenerate or check with `python -m atalanta.metrics.sanity [--check]`. The committed files must
equal the generator's output (`tests/eval/test_sanity_subsets_known_truth.py`).
