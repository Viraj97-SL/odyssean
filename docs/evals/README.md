# Golden sets (docs/evals)

Format for the evaluation sets read by the metrics harness (FR-35). The checks live in
`src/odyssean/metrics/golden.py` and run in `tests/eval/test_golden_set_hygiene.py`.

All sets here are **silver (AI-labelled)**: two different LLMs label independently and a third
adjudicates (decision D4). Nothing is human-labelled, and reports say "vs silver labels". The
`sanity/` subset is the exception: it is synthetic, with ground truth known by construction.

**Human sets (SPEC-005).** Decision D4 (silver labels) is superseded for the SPEC-005 sets by human
labels: the maintainer's labels under `docs/evals/human/` are ground truth. Silver labels may still
exist but are never ground truth. See [SPEC-005](../specs/SPEC-005-measured-ai-layer-and-agents.md)
and the draft [rubric](human/rubric.md).

## Layout of one stage folder (`docs/evals/<stage>/`)

| File | Content |
|---|---|
| `README.md` | purpose, task definition, rubric version, how to run |
| `rubric.md` | written labelling rubric with 3 to 5 worked examples |
| `golden.jsonl` | frozen silver items; a changed set becomes `golden.v2.jsonl` plus a new manifest |
| `sanity/*.jsonl` | small synthetic subset, hand-verifiable (required for every stage) |
| `manifest.json` | the freeze record, below |

The `redteam/` and `fairness/` folders use their own layouts and are not golden sets.

## Item (one JSON object per line)

| Field | Rule |
|---|---|
| `item_id` | unique across the golden file and sanity subset |
| `split` | `dev` or `held_out` in `golden.jsonl`; `sanity` in `sanity/` |
| `label_quality` | `silver_ai` in `golden.jsonl`; `synthetic_known` in `sanity/`, and only there |
| `provenance` | `synthetic` or `public`; `public` items also carry `source_url` |
| `input`, `labels` | stage-specific objects, documented in the stage README |
| `adjudicated` | true when the third model decided a disagreement |

Items must contain no personal data: no emails, phone numbers, profile URLs, handles or
recruiter names (the FR-15 patterns are checked on every file in this folder), no real CVs, and
no real posting text that has not been stripped.

## Manifest

`stage`, `set_version`, `rubric_version`, `golden_file`, `golden_sha256`, `frozen_on`,
`labellers` (at least two, with different `model_id` and `family`, each with `prompt_sha256`),
`adjudicator`, `kappa`, `pabak`, `dropped_low_confidence`. A set is not frozen while `kappa` is
below 0.6. Never tune prompts or thresholds on the `held_out` split.

## Sanity subsets

`python -m odyssean.metrics.sanity` regenerates the synthetic sanity files (`attributes/`,
`skills/` and `dedup/`) from structured specs; `--check` fails if the committed files differ. Each
stage folder's README says what its items and labels are.
