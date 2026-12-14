"""Human-labelling workstream of SPEC-005: sampling, text cache, label files, freeze and verify.

Nothing here may import `odyssean.llm`, `odyssean.enrich` or `odyssean.match` (SPEC-005 FR-5,
checked by `tests/unit/evals/test_no_generated_labels.py`): a label is a human's choice, never a
system's guess.
"""
