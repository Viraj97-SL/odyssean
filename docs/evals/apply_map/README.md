# apply_map: field-mapping replay (FR-29)

`odyssean metrics apply-map` replays the 20 hand-written localhost mock ATS forms
(`tests/fixtures/apply/{greenhouse,lever,ashby}`, each with a `.truth.json`) against the field
mapper and a synthetic profile, and reports per ATS: mapping accuracy, unmapped rate, wrong-fill
rate, required-field coverage (read-back mismatches need the browser arm and are reported as not
measured here), with seeded bootstrap 95% intervals.

`baseline.json` is the committed gate: `--baseline docs/evals/apply_map/baseline.json` exits 1 when
accuracy falls below the baseline minus the tolerance, or the wrong-fill rate rises above it plus
the tolerance. Regenerate it deliberately with `--write-baseline` and review the diff. Targets stay
provisional until EXP-013. The deterministic-plus-LLM arm is `not_run` until an answerer is wired.
