---
name: odyssean-evals
description: Run Odyssean's pre-registered evaluation workflow with human labels, frozen sets, replayed LLM recordings and the regression gate. Use when the user wants to sample or label evaluation data, run an EXP experiment, freeze results, render the results page, or check the eval gate. Enforces honest labelling and frozen decision rules.
---

# Odyssean evaluations

Each experiment is a pre-registered document under `docs/experiments/` (`EXP-019`, `EXP-020`, `EXP-021` and others). Its question, metrics and decision rule are fixed before it runs. Read the EXP document first and run what it says. Check any option with `odyssean eval <command> --help`.

## Two rules that are never negotiable

1. **Never fabricate labels.** Labels are the maintainer's human judgement. Do not fill, guess, infer, copy from a model, or "suggest and save" a label. `odyssean eval label set` saves what the user decided, item by item. If the user has not given a value, leave the item unlabelled or ask. `unsure` and `skip` are valid answers, and the labelling rubric is `docs/evals/human/rubric.md`.
2. **Never edit a decision rule after results exist.** Do not change an EXP document's metrics, thresholds, arms or decision rule, the tolerances in `docs/evals/gates.toml` or its lock, or a frozen manifest to make a result pass. A change after the fact is a new, dated EXP or a new set version, with a written reason. If a result is bad, report it as it is.

## Workflow

1. **Sample.** `odyssean eval sample` draws postings, duplicate pairs and CV-job pairs to label from the local database. The same `--seed` and corpus give the same sample.
2. **Label by hand.** `odyssean eval label status` shows progress, `odyssean eval label show` prints the next item, and `odyssean eval label set <set_name> <item> ...` saves a label. The sets are `postings`, `pairs` and `relevance`. Labelling is the user's work; do not run `label set` on your own.
3. **Freeze.** `odyssean eval freeze <set_name>` freezes a fully labelled set under `docs/evals/human` with a manifest. `odyssean eval verify` recomputes the hashes of frozen sets. A frozen set is not edited; a new version is a new set.
4. **Run.** `odyssean eval run EXP-019 --pairs <file>` (or `--from-labels <set>` to build the pair file first). It replays recorded LLM answers by default: no network, no spend. A live run needs both `--live` and `--approve-usd <amount>`, and the amount must cover the printed estimate. Only run `--live` when the user has approved a specific amount in this conversation. Live runs are for creating recordings, not for routine checks.
5. **Freeze results.** `odyssean eval freeze-results EXP-019` writes the latest stored run of each arm to committed results files.
6. **Report.** `odyssean eval report` renders every EXP with its frozen results, or "not run yet" and why. `odyssean eval report --check` writes nothing and exits 1 if the page is stale.
7. **Gate.** `odyssean eval gate` replays the frozen metrics from recordings and fails on a regression beyond tolerance, or on a changed prompt hash or model id without refreshed recordings. It needs no network and no spend; run it before proposing a change to prompts, models or matching.

## Reporting

Quote the numbers and intervals from the command output or the frozen results files, with the EXP id. Say which arms were skipped and why. Do not round a failing result into a pass, and do not drop an arm that did badly.
