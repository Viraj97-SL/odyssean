# pii: PII detection evaluation set

CV text with known entity spans, for the redaction layer and its detectors (SPEC-002 FR-8, FR-34;
harness `metrics pii`, C66). Everything is synthetic: documents are rendered from the invented
personas and their variants (`odyssean.metrics.personas`, `scripts/cvgen/variants.py`), and every
planted identifier sits in a range reserved for fiction. Ground truth is known by construction
(`label_quality: synthetic_known`); no model labelled anything, so this folder has no rubric or
kappa and is not a silver set.

## Format (`pii.jsonl`, one document per line)

| Field | Content |
|---|---|
| `doc_id`, `persona_id`, `style` | `plain`, `protected` (adds personal details and referees) or `traps_only` |
| `text` | CV text; offsets are Python string indices (code points), end exclusive |
| `entities` | `type`, `start`, `end`, `text`, `block` (`header`, `personal` or `referee`) |
| `traps` | `start`, `end`, `text`, `kind` (`ambiguous_word` or `number`): look like PII, are not |
| `canaries` | the persona's planted identifiers, for cross-checking |

Entity types: `person_name`, `email`, `phone`, `postcode`, `ni_number`, `address`, `url`,
`date_of_birth`. Referee names, emails and phone numbers are entities too (third-party PII).
A detector scores recall on `entities` and false positives on `traps` ("Spark", "Jordan",
"Julia", "Ray", version numbers and record counts).

## Regenerate or check

`python -m cvgen.pii_set docs/evals/pii [--check]` (with `scripts` on `PYTHONPATH`, as pytest
does). `manifest.json` records the SHA-256 and the counts. Do not edit the files by hand.

## Baseline for the CI gate

`baseline.json` holds the committed per-template numbers that `odyssean metrics pii` gates on
(tolerance 0.02; a rate worse than its baseline by more than that exits 1). It records what the
current deterministic code scores, not the provisional targets of SPEC-002 section 7. Refresh it
deliberately with `--update-baseline` and commit the change with the reason.
