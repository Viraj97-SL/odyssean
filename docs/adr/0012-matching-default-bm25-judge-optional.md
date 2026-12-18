# ADR-0012: BM25 stays the matching default; dense, hybrid and the LLM judge stay optional
- Status: Accepted
- Date: 2026-12-18
- Deciders: Repo maintainer (labels set and live judge run approved 2026-12-18)
- Related: SPEC-005 Decision 3 (D3), TEST_STRATEGY row 13; [EXP-019](../experiments/EXP-019.md), [EXP-021](../experiments/EXP-021.md); supersedes the provisional comparisons EXP-010 and EXP-012

## Context
Matching ranks open postings against a CV. The shipped default is BM25. The repo also ships optional arms: SBERT and JobBERT-v2 embeddings, a hybrid of BM25 and SBERT fused by reciprocal rank, a cross-encoder reranker, and an LLM judge that reorders the top of the list. EXP-019 pre-registered a rule for adopting a ranking arm: its paired 95% interval of nDCG@10 minus BM25 must exclude zero on the positive side. EXP-021 pre-registered a rule for trusting the judge: Cohen's kappa against the maintainer's grades, on the collapsed relevant/not-relevant classes, must be at least 0.6. Both ran on 2026-12-18 on the maintainer's frozen relevance labels (rubric-v1): 150 graded pairs over 3 synthetic personas.

## Options considered
### Option A: Keep BM25 as the default (current)
Pros: best or tied on these labels (nDCG@10 0.804); 15 ms per query on CPU; no model download. Cons: lexical only.
### Option B: Make hybrid RRF the default
Pros: the highest point estimate (0.806). Cons: +0.002 over BM25, interval [-0.095, +0.061], so no measured gain; 2.7 s per query on CPU; needs the `ml` extra and a pinned model.
### Option C: Turn on the reranker and the LLM judge
Pros: none measured. Cons: the reranker was not run, because it needs about 2.3 GB of memory and the run machine had about 0.8 GB free. The judge failed calibration with kappa 0.395 (rule: 0.6) and grades 0.43 above the human on average. It also costs money per query.

## Decision
Option A. No arm met EXP-019's rule and the judge did not meet EXP-021's, so the default is unchanged. SBERT, JobBERT-v2 and hybrid stay optional behind their extras. The judge stays optional and is reported as uncalibrated wherever it is offered.

## Consequences
- No new default dependency, and no model download for the default install.
- The evidence is thin. There are only 3 queries, so this decision rules out large wins only, and a small real gain from hybrid could exist. It is recorded as "not shown", not as "absent".
- The judge's measured generosity (+0.43 grades) is a known property; any feature that uses it must say so.
- Revisit trigger: a relevance set with at least 30 queries, a run of the reranker arms on a machine with enough memory, or a new judge prompt or threshold. Each needs its own pre-registered EXP, because the rules of EXP-019 and EXP-021 are frozen.
