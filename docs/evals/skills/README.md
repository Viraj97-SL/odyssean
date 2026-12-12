# skills: sanity subset

Stage 5a skills extraction.

Only the synthetic `sanity/` subset exists so far; the silver (AI-labelled) set, its rubric and
its manifest come with the labelling work (T72 to T77). These items are not labelled by any model:
they are rendered from structured specs, so the label is known by construction and can be checked
by reading the item (`label_quality: synthetic_known`, `provenance: synthetic`).

One posting per line: `input` as above; `labels.skills` is the sorted list of canonical lexicon labels the text names (empty for a posting that names none). Skills are written in forms the lexicon accepts, and company names contain no skill words.

Regenerate or check with `python -m atalanta.metrics.sanity [--check]`. The committed files must
equal the generator's output (`tests/eval/test_sanity_subsets_known_truth.py`).
