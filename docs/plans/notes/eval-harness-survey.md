# Survey note: inspect-ai, promptfoo, DeepEval (PLAN-005 L17)

Status: **not evaluated hands-on.** Nothing here was installed, run or read from the
projects' repositories while writing this note (it was written offline). The harness in
`src/odyssean/agents/` is deliberately small and self-contained; this note only records what a
future survey would have to check before any of the three is adopted or used as a reference.

## What our harness needs (the comparison yardstick)

- pass@k and pass^k with the unbiased estimators (FR-12).
- Record and replay of model calls, offline by default (FR-13, NFR-9).
- Deterministic oracles only, no LLM judge (FR-10).
- Per-step transcripts with hashes and no content (FR-11, NFR-3).
- Spend caps and an approval estimate before live runs (FR-14, NFR-1).
- No new base dependency; the weekly snapshot image stays unchanged (NFR-6).

## To check for each of inspect-ai, promptfoo and DeepEval

| Question | Why it matters | Result |
|---|---|---|
| Licence file (text, not the README badge) | Must be compatible with Apache-2.0; the licence gate (T-29) denies AGPL and source-available licences as dependencies | not checked |
| Maintenance: last release, open-issue response, release cadence | A stale harness becomes our problem | not checked |
| Language and install footprint (promptfoo is, as far as I recall, a Node tool, which would add a second toolchain; unverified) | Python 3.12 and uv only is the project stack | not checked |
| Transitive dependency count and size | NFR-6 and the pin-everything rule | not checked |
| Does it send telemetry or call a hosted service by default | NFR-1, NFR-3: no network in CI, no data leaving | not checked |
| Native support for pass^k or repeated trials | We would otherwise add it ourselves | not checked |
| Record and replay of provider calls | FR-13 | not checked |
| Does it allow a no-LLM scorer only | FR-10 | not checked |
| Transcript and log format, and whether content can be excluded | FR-11 | not checked |

## Decision for now

Keep the own harness. Revisit only with the answers above written into an EXP file. No claim
about any of the three tools in this note should be treated as fact until that survey is done.
