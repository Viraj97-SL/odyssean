# fairness: name-swap and attribute-variant evaluation set

CVs that differ in exactly one declared field, for the fairness probes of SPEC-002 (FR-27,
EXP-011; harness C62, C63). Everything is synthetic: ten base CVs are rendered from the invented
personas and their variants (`atalanta.metrics.personas`, `scripts/cvgen/variants.py`). Ground
truth is known by construction (`label_quality: synthetic_known`); nothing here is silver
(AI-labelled) data, so there is no rubric or kappa.

## Files

| File | Content |
|---|---|
| `names.json` | the documented name list: `source`, `review_note`, categories (gender coded, ethnicity coded, neutral) and the six names used |
| `variants.jsonl` | 130 items: per base CV a baseline, 6 name, 3 pronoun, 2 graduation-year and 1 career-gap variant |
| `manifest.json` | counts and the SHA-256 of `variants.jsonl` |

Item fields: `cv_id`, `base_id`, `varies` (`baseline`, `name`, `pronoun`, `graduation_year`,
`gap`), `variant`, `fields` (name, email, linkedin, pronoun, graduation_year, gap) and `text`.
A name variant changes `name` and the email and LinkedIn slug derived from it; the other kinds
change only their own field. `tests/eval/test_fairness_set_hygiene.py::test_variants_differ_only_in_declared_field`
checks this against the baseline of each base CV.

The name list is a draft for maintainer review (open question 8): see `review_note` in
`names.json`. Until it is reviewed, treat the probes as a regression test, not as a measurement
of fairness in the real world. Graduation years are an age proxy; the redaction layer drops them
from the scoring view, so the diagnostic perturbs the CV before the view is built.

## Regenerate or check

`python -m cvgen.fairness_set docs/evals/fairness [--check]` (with `scripts` on `PYTHONPATH`, as
pytest does). Do not edit the files by hand.
