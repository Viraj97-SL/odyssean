# Where agents and LLM stages beat rules, and where they do not

Status: Signed off by the maintainer on 2026-12-18 (task L96), partial results (EXP-019 to EXP-024 run; the EXP-019 judge arm is skipped).

Written for [SPEC-005](../specs/SPEC-005-measured-ai-layer-and-agents.md) FR-60 (plan task L95 in [PLAN-005](../plans/PLAN-005.md)). Every figure that will appear here has to come from a committed result file and be linked next to it. Results exist for EXP-019 to EXP-023. Each row below cites its file, and nothing here claims more than those files show. The maintainer reviewed and signed it off on 2026-12-18 (task L96); the demo is still to be recorded by the maintainer.

## Question

For a job-search toolkit whose production core is deterministic, does each added AI stage (dense or hybrid matching, a reranker, an LLM judge, LLM enrichment, an employer-discovery agent, a market-analyst agent) beat the rule it would replace, by more than the noise of a small sample, and at what cost in money, latency and risk? Rules stay the default wherever the answer is no ([SPEC-005](../specs/SPEC-005-measured-ai-layer-and-agents.md), problem statement).

## Method

- The maintainer labels the evaluation sets by hand, in a blind tool that cannot suggest a value ([rubric](../evals/human/rubric.md)). One labeller; the labeller's agreement with themselves on repeated items is recorded as a ceiling.
- Each experiment is written down before it runs, including the decision rule, and a check fails if the rule changes after results exist ([EXP-019](../experiments/EXP-019.md), [EXP-020](../experiments/EXP-020.md), [EXP-021](../experiments/EXP-021.md), [EXP-022](../experiments/EXP-022.md)).
- Differences are reported with paired bootstrap intervals, and an arm only counts as better when the interval excludes zero ([EXP-019](../experiments/EXP-019.md)).
- LLM answers are recorded once under an approved cost estimate and replayed offline afterwards, so CI and reruns spend nothing.
- Negative results are recorded as results, not dropped.

## Baselines

| Stage | Deterministic baseline | Source |
|---|---|---|
| Matching | BM25 over the job text | [EXP-019](../experiments/EXP-019.md) |
| Enrichment (role family, seniority, salary) | The shipped rules | [EXP-020](../experiments/EXP-020.md) |
| Judge | Chance, with the labeller's own repeat agreement as the ceiling | [EXP-021](../experiments/EXP-021.md) |
| Agent runtime | The hand-written loop | [EXP-022](../experiments/EXP-022.md) |
| Employer discovery (Agent A) | Seed lists and slug probing, no LLM; in progress | [PLAN-005](../plans/PLAN-005.md) |
| Weekly analyst (Agent B) | A template commentary built from the same metrics; in progress | [PLAN-005](../plans/PLAN-005.md) |

## What was built

- An evaluation harness: a human labelling tool, a run manifest, record and replay of LLM calls, a live-run guard that needs an approved estimate, and pass@k and pass^k estimators for agents ([PLAN-005](../plans/PLAN-005.md)).
- An LLM enrichment classifier with schema validation and rule fallback, and a hybrid router that sends only uncertain fields to the LLM ([EXP-020](../experiments/EXP-020.md)).
- An agent runtime with step, call, cost and wall-time caps, an executor-enforced tool allowlist, fenced untrusted tool results and a proposal store that needs human approval ([EXP-022](../experiments/EXP-022.md)).
- A Pydantic AI adapter behind the same runtime protocol. Its dependency footprint was measured while building it: five packages added to the lock and about 17.6 MiB installed ([L63 note](../plans/notes/L63.md), a single laptop run described there as indicative).
- A read-only MCP server ([note](../plans/notes/mcp-owasp-checklist.md)) and a Grafana monitoring pack ([runbook](../runbooks/grafana-monitoring.md)).
- Agent A (employer discovery) and Agent B (market analyst): in progress on other branches, not described here until merged.

## Results

The table is driven by the generated [results page](../evals/RESULTS.md). A cell is filled only from a frozen results file linked there.

| Experiment | Question | Result |
|---|---|---|
| [EXP-019](../experiments/EXP-019.md) | Does any step beyond BM25 rank jobs better? | Not shown. BM25 nDCG@10 is 0.804; hybrid is +0.002 with an interval that includes zero; SBERT is lower and JobBERT-v2 clearly worse. The bge reranker on top of hybrid is the best arm at 0.869, +0.066 over BM25, but its interval [-0.056, +0.301] also includes zero and it takes 22 s per query on CPU. Only 3 queries, so only large gains could be seen ([results](../evals/human/relevance/results/EXP-019.json)). |
| [EXP-020](../experiments/EXP-020.md) | Does an LLM or hybrid beat the rules on enrichment? | On accuracy, yes and by far: role family 0.925 against 0.380, seniority 0.900 against 0.685. But at $3.07 per 1,000 postings it fails the pre-registered $1.00 limit, so the rules stay the default ([results](../evals/human/postings/results/EXP-020.json)). |
| [EXP-021](../experiments/EXP-021.md) | Does the LLM judge agree with the human grades? | Not enough. Kappa is 0.395 against a rule of 0.6, and the judge grades 0.43 higher than the human on average; it stays optional ([results](../evals/human/relevance/results/EXP-021.json)). |
| [EXP-022](../experiments/EXP-022.md) | Does a framework beat the hand-written loop? | No. Both arms tied on behaviour with identical model output; Pydantic AI adds 10 packages against a limit of 5 and imports in 2.22 s against 0.51 s ([results](../evals/agents/results/EXP-022-hand-written.json)). The scenario pass rates do not measure capability (see the EXP-022 analysis). |
| EXP-023 | Do the agents beat their deterministic baselines? | No, on these scenarios and this model. Agent A found fewer new boards than its baseline (accept rate 0.375 against 0.542 on 24 new names, paired difference -0.167, interval below zero), at about a third of the fetches. Agent B produced an accepted draft in 2 of 18 runs against 6 of 6 for the template, mostly because of a reply-format failure. Both baselines stay the default. See [EXP-023](../experiments/EXP-023.md) and [the frozen results](../evals/agents/results/EXP-023.json) |
| [EXP-024](../experiments/EXP-024.md) | Can a shorter LLM prompt pass the cost limit and still beat the rules? | It passes the cost limit at $0.73 per 1,000 postings, but not the rules. Role family improves (0.485 against 0.380) while seniority falls (0.350 against 0.685), so the primary metric is -0.115 [-0.165, -0.062] against the rules, and they stay the default ([results](../evals/human/postings/results/EXP-024.json)). |

## Limits

- One labeller. The labels are one person's judgement, so agreement with other people is unknown.
- Small sets. Intervals will be wide and a real difference smaller than the minimum detectable difference stated in [EXP-019](../experiments/EXP-019.md) cannot be seen.
- One provider and one model family for the LLM arms, unless the optional cross-check in [EXP-021](../experiments/EXP-021.md) is approved and run.
- The match set uses persona CVs, not real applicants.
- Replay proves that a recorded run is reproducible, not that a live provider has not changed since.

## Cost

EXP-022: 33 recorded calls, 9758 input and 7494 output tokens, $0.071 at the cap prices of $1.50 and $7.50 per million tokens ([results](../evals/agents/results/EXP-022-hand-written.json)). Each arm was recorded once, so the live spend was about twice the recorded cost. Other experiments are not run yet; see the [results page](../evals/RESULTS.md).

EXP-021: 150 recorded judge calls, $0.229 at the same cap prices ([results](../evals/human/relevance/results/EXP-021.json)). EXP-020: 393 live calls (two LLM arms over 200 postings), about $1.21 at the cap prices; the 194 recordings that replay it hold $0.596 ([results](../evals/human/postings/results/EXP-020.json)). EXP-019 made no LLM call ([results](../evals/human/relevance/results/EXP-019.json)).

## What would change the conclusion

- A frozen results file in which an LLM arm's interval over its baseline excludes zero, under the decision rule fixed in advance, would move that stage from "keep the rule" to "candidate default" (the rule lives in each EXP document above).
- A larger or second-labeller set that reverses a result would supersede the experiment, not edit it.
- A provider or model change that moves a frozen metric beyond its tolerance fails the CI gate ([gate tolerances](../evals/gates.toml)).
