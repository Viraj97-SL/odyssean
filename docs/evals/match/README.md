# match: sanity pools

Per-persona posting pools for the matching evaluation (SPEC-002 FR-33). Three invented personas
(`odyssean.metrics.personas`) each have 150 postings in `sanity/<persona_id>.jsonl`, 450 in all.

These are synthetic sanity items (`label_quality: synthetic_known`, `provenance: synthetic`):
every posting is rendered from a structured spec, and its grade (0 to 3) follows one written rule
from the posting's role, its seniority gap to the persona and the share of its skills the persona
has (`grade_for` in `odyssean.metrics.match_sanity`). The grade can be re-derived from the title
and the "Our stack" sentence alone, which `tests/eval/test_match_sanity_known_truth.py` does.

| Grade | Meaning | Count per persona |
|---|---|---|
| 3 | the persona's target role, same seniority, at least two thirds of the skills are the persona's | 30 |
| 2 | target role within one level, at least one third of the skills match | 40 |
| 1 | an adjacent role with matching skills, or the target role two or more levels away | 40 |
| 0 | a different role: no shared skills, or only keywords | 40 |

No model labelled these. The silver (AI-labelled) grading of the same postings, with its rubric
and manifest, is a later task (C11); how closely those labels agree with this known truth is a
check on the labellers.

Regenerate or check with `python -m odyssean.metrics.match_sanity [--check]`. The committed files
must equal the generator's output.

## Baseline for the CI gate

`baseline.json` holds the committed nDCG@10 and the tolerance (0.02) that `odyssean metrics match`
gates on: it exits non-zero when nDCG@10 falls below the baseline minus the tolerance. It is the
degraded path (BM25 and skill coverage, no embedder or reranker) on the sanity pools above, until
a frozen silver set replaces them (C11). Refresh it deliberately with
`odyssean metrics match --update-baseline` and commit the change with the reason.
