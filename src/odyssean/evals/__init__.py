"""SPEC-005 evaluation workstreams.

Human labelling: sampling, text cache, label files, freeze and verify. Nothing in the labelling
modules may import `odyssean.llm`, `odyssean.enrich` or `odyssean.match` (SPEC-005 FR-5, checked by
`tests/unit/evals/test_no_generated_labels.py`): a label is a human's choice, never a system's guess.

Experiment harness: manifests, arm runners, pre-registration checks.
"""
