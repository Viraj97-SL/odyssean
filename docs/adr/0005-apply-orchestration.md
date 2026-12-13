# ADR-0005: Apply orchestration, hand-written flow or LangGraph
- Status: Proposed (drafted from EXP-017; awaiting the maintainer's decision)
- Date: 2026-12-13
- Deciders: Repo maintainer (not yet decided)
- Related: SPEC-003 (FR-25, NFR-3); PLAN-003 A14, A62, A63, A64; [EXP-017](../experiments/EXP-017.md); [ADR-0001](0001-architecture-and-stack.md) (LangGraph revisit)

## Context
Assisted apply needs a small, resumable flow: planned, approval, opening, filling, awaiting the user, with CAPTCHA stop, crash recovery that never re-fills, and a hash-chained audit trail. The `ApplyFlow` protocol (`src/odyssean/apply/flow/protocol.py`) lets implementations be swapped, and one conformance suite checks every implementation. ADR-0001 deferred the question whether LangGraph earns a place; EXP-017 compared a LangGraph prototype with the hand-written flow.

## Options considered
### Option A: hand-written flow on the persisted state machine (current default)
Pros: 128 lines, no new dependency, about 4 ms import, 8 of 8 conformance, state lives in one place (the store). Cons: sequencing logic is ours to maintain; no ready-made checkpoint, interrupt or graph tooling.
### Option B: LangGraph behind the same protocol, as an optional extra only
Pros: 8 of 8 conformance with the unchanged suite; familiar graph model if the flow ever grows real branching. Cons (measured): 167 lines (+30%), 15 new packages and about 12 MB, about 1.7 s import, a telemetry-capable client (langsmith) in the tree, and no recovery benefit because the safety properties sit in the state machine and store, not in the orchestrator. Using its checkpointer would add a second state store, which was not built and not recommended.
### Option C: LangGraph as the default
Not supported by the evidence: it would put the 15 packages in the base install for no gain, against NFR-3 (no agent framework in the apply path) and the light-install goal.

## Decision
Proposed: Option A stays the default. LangGraph stays out of the base install in every case; Option B remains available only as the opt-in `apply-langgraph` extra, unused by the CLI and services, kept while the comparison is useful and removable once this ADR is accepted. Revisit if the flow gains real branching (several forms in parallel, multi-step ATS wizards) or if a timeout scenario is added to the conformance suite and exposes a difference.

This decision belongs to the maintainer; this text is a draft built from EXP-017 and changes status only when the maintainer says so.

## Consequences
- Positive (if accepted): no new base dependency; one state store; the protocol keeps the door open.
- Negative / accepted trade-offs: we own the sequencing code; the prototype and extra carry a small maintenance cost until removed.
- Limits of the evidence: one machine, one prototype by the baseline's author, no timeout scenario, no checkpointer-backed variant (see EXP-017).
