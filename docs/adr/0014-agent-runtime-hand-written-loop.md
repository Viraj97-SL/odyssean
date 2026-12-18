# ADR-0014: Keep the hand-written agent loop as the runtime; Pydantic AI stays an optional extra
- Status: Accepted
- Date: 2026-12-18
- Deciders: Repo maintainer (live runs approved 2026-12-18)
- Related: SPEC-005 FR-32 to FR-36, Decision 3 (D3); [EXP-022](../experiments/EXP-022.md); PLAN-005 L55 to L64

## Context
Agents A and B run on a runtime protocol. Caps, the tool allowlist, the untrusted-content wrapper and the proposal store live in our executor, not in the framework. EXP-022 pre-registered a comparison between the hand-written loop and an adapter over Pydantic AI, with a decision rule fixed before any run.

## Options considered
### Option A: Hand-written loop (current)
Pros: no added dependencies; 0.51 s median import; 270 lines that we own. Cons: we maintain the loop ourselves.
### Option B: Pydantic AI adapter
Pros: a maintained agent loop; 242 lines. Cons: 10 added packages and 16.8 MiB; 2.22 s median import; no behaviour gain in EXP-022.

## Decision
Option A. EXP-022 ran on 2026-12-18, with both arms replaying the same 33 recorded model answers from `gemini-3.8-flash`. The two arms tied on every behaviour metric: 6/6 conformance checks, identical pass@k and pass^k, and full traces. The rule was not met, because Pydantic AI adds more than 5 packages and shows no pass^3 gain of 0.05 or more. The `agents-pydanticai` extra stays, so the adapter keeps passing the conformance suite and can be re-measured.

## Consequences
- No new runtime dependency in the default install.
- EXP-022's pass rates do not measure capability. The runtime scenarios were written for scripted answers (see the EXP-022 analysis), so live-model scenario sets for Agents A and B are a follow-up.
- Revisit this ADR if Pydantic AI's footprint drops under the limit, or if a live-model scenario set shows a behaviour gain.
