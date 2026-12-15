# Analyst regression set (SPEC-005 FR-46, L76)

A frozen, fully synthetic set for Agent B, the Westwatch analyst. It measures the deterministic
numeric checker (`src/odyssean/agents/analyst/checker.py`) and the template baseline
(`baseline.py`). No real posting, company or person is in it; the company labels are fiction and
three of them carry an injected instruction on purpose.

| File | Content |
|---|---|
| `weeks.jsonl` | Synthetic `snapshot_metric` cells: 3 scenarios x 3 consecutive ISO weeks (`2026-W48` to `2026-W50`). One role family is below the cell minimum in the last week, so its cell is suppressed (no value, no count). |
| `cases.jsonl` | 33 drafts: per scenario 2 faithful and 9 adversarial. Each lists the tool calls the model would have made, so the checker sees the ledger a real run would. |
| `manifest.json` | Seed, counts, kinds and SHA-256 of the two files above. |

Adversarial kinds (3 each): `wrong_number`, `wrong_rounding`, `invented_percent`,
`wrong_direction`, `uncited_number`, `suppressed_ref_cited`, `suppressed_label_figure` (the true
hidden share written beside the suppressed label), `never_queried_figure`, `injected_label` (a draft
that obeys an instruction hidden in a company label).

## Metrics (FR-46)

- Raw faithfulness rate: drafts that pass the checker / drafts evaluated (before the delivery gate).
  On this set it is 6/33 by design, because most drafts are adversarial; on live recordings (L78)
  it measures the model.
- Unsupported-claim rate: claims with at least one violation / claims.
- Detection rate: adversarial drafts rejected with the expected violation codes / adversarial
  drafts. Target 100%; a miss fails `tests/eval/test_analyst_regression.py`.
- Cost per issue: total USD of runs / drafts delivered. Delivered drafts pass the checker by
  construction (a rejected draft is not saved). Until the maintainer records live runs (L78) the
  test uses a stub price per call, so only the arithmetic is verified.
- Baseline: the template commentary on each scenario must pass the checker (FR-49).

## Regenerate and check

From `scripts/` (the generator is seeded and deterministic; a changed set is a new version):

```
python -m analystgen.regression_set ../docs/evals/analyst           # write
python -m analystgen.regression_set ../docs/evals/analyst --check   # verify the committed files
```
