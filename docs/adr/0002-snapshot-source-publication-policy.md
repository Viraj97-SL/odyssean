# ADR-0002: Snapshot source publication policy
- Status: Accepted
- Date: 2026-12-12
- Deciders: Repo maintainer
- Related: SPEC-001 (FR-4, FR-13, FR-37 to FR-40, NFR-8); PLAN-001; R-03 (sections 5.4, 5.6, 6, 8); THREAT_MODEL T-16, T-32, section 7.5 and 8; R-00 open questions 1 and 2

## Context
The maintainer operates one thing: the weekly UK/London AI/ML job-market snapshot (an email and LinkedIn-ready charts). The first design (R-00, SPEC-001 Draft) restricted it to ATS feeds, the sponsor register and ONS data, because Adzuna and DWP Work Hub terms restrict commercial or published use (R-03 [S1][S6]) and R-03 is not legal advice.

On 2026-12-12 the maintainer decided the snapshot is NON-COMMERCIAL: it is posted on the maintainer's personal LinkedIn and sent by personal email, with no revenue, sponsorship or paid distribution. That removes the main reason for the narrow default, but not the need to control what is published. The decision must also hold for other people who run the snapshot job from this open-source repo and may have a different (commercial) situation.

Facts and limits that shape the design:
- Adzuna, Reed, DWP Work Hub, HN and search-proxy services each carry terms about reuse, attribution or non-commercial use. No provider has confirmed in writing that this snapshot fits them. R-03 could not retrieve some terms (Reed, Jooble, Careerjet, The Muse, Greenhouse developer terms).
- UK law pushes toward aggregate-only publication and personal-data stripping (R-00 F9; R-03 5.3, 5.4). Database-right risk concentrates on publishing row-level copies of one board.
- Terms change (Recruitee token from 10 Feb 2027, Indeed 2026; R-03 section 8).

## Options considered
### Option A: ATS feeds, sponsor register and ONS only (the SPEC-001 Draft default)
- Pros: lowest legal exposure; nothing to review for Adzuna, Reed or DWP; simple to explain.
- Cons: much thinner coverage and weaker salary signal (Adzuna and Reed carry structured salary and a broad employer set); the maintainer's old series came from Adzuna/Reed, so the series break is large; resolves a risk that the maintainer's non-commercial status already largely addresses.
- Cost: low engineering. Risk: a snapshot that is less useful and less comparable to v0.x.

### Option B: All sources, aggregates only, gated per source by a richer policy field plus a `snapshot.use` setting (chosen)
- Pros: full coverage; the gate is explicit and testable; non-commercial status is an auditable operator assertion recorded in each manifest; fails closed when unset; a source can be switched to `never` with one change; per-source series (FR-44) keep source bias visible.
- Cons: relies on the maintainer's reading of "non-commercial", which no provider has confirmed; ongoing review burden; a richer schema than a boolean.
- Cost: moderate (field, gate, manifest, review check). Risk: terms change or the reading is challenged; mitigations below.

### Option C: Seek written permission from Adzuna, Reed and DWP first, then use them
- Pros: strongest position; removes the interpretation risk for those sources.
- Cons: slow, may never be answered, blocks M4; permission may be narrower than the use.
- Cost: calendar time. Risk: stalls the milestone. Kept as the upgrade path if the snapshot is ever monetised.

### Option D: Keep a single boolean `publishable_in_aggregate` and set it to true for everything
- Pros: no schema change.
- Cons: cannot express "only while non-commercial"; the flag would silently stay true if the use changes or if someone else runs the job commercially; no place for the condition to be recorded.
- Cost: lowest. Risk: highest, because it hides the one condition the decision depends on.

### Option E: Publish row-level or top-employer lists to make the snapshot richer
- Pros: more engaging.
- Cons: database-right and personal-data exposure (R-03 5.3, 5.4); contradicts the aggregate-only rule.
- Cost: n/a. Rejected without further analysis.

## Decision
We choose **Option B**.

1. Every connector declares `publication: Literal["aggregate_ok", "aggregate_noncommercial", "never"]` and a non-empty `attribution` string (required unless `never`). `publishable_in_aggregate` is removed.
2. The snapshot builder includes `aggregate_ok` sources always, `aggregate_noncommercial` sources only when configuration sets `snapshot.use = noncommercial` (no default: unset fails closed), and never includes `never` sources. Excluded sources are listed in the manifest with the reason. Forcing an ineligible source exits with code 3.
3. Initial assignments: `aggregate_ok` for ATS feeds, sponsor register, ONS and Companies House (open data and documented public endpoints); `aggregate_noncommercial` for Adzuna, Reed, DWP Work Hub, HN, The Muse and the opt-in search-proxy connectors (Tavily, SerpAPI); `never` for JobSpy and Lightcast (JobSpy scrapes boards directly; Lightcast data is licence-restricted). The `never` assignments are my conservative inference, not part of the maintainer's decision, and are easy to change.
4. Unchanged guardrails: aggregates only, cells with n<20 suppressed (with complementary suppression), no full descriptions, no personal data (FR-15 strip on ingest), per-source attribution plus a statement that the publication is non-commercial, and a methodology note with the source mix.
5. `tos_reviewed_on` is reviewed quarterly; the snapshot build exits non-zero if any source it would publish is overdue.

## Consequences
- Positive: full-coverage snapshot comparable to the v0.x series; the policy and the condition it depends on are in code, in every manifest and in the docs; other operators must make the non-commercial assertion themselves.
- Negative / accepted trade-offs: the maintainer carries legal risk that no provider has confirmed in writing. SPEC-001 and R-03 are not legal advice.
- Residual risks, stated plainly:
  - Provider terms can change at any time; a change could make past posts non-compliant. Mitigation: quarterly review enforced by the build gate (T-32), one-line `never` override, correction note and re-run from the manifest.
  - "Non-commercial" is the maintainer's reading. A provider could argue that promotional value (a public LinkedIn presence tied to a job search or an open-source project) is not purely non-commercial. Mitigation: aggregates only, attribution, no revenue, and no further claim than the decision states.
  - Search-proxy services (Tavily, SerpAPI) have their own terms separate from the sites they index; these have not been read. They must be reviewed when each connector ships, and may move to `never`.
  - Reed, The Muse and Greenhouse developer terms were not retrieved in R-03; assignments for them rest on that gap.
  - If revenue, sponsorship or paid distribution ever attaches to the snapshot, `use` must no longer be set, `aggregate_noncommercial` sources drop out automatically, and written permission is needed before they return (Option C).
  - Solicitor review is deferred to before M7 (decision D5), not before M4.
- Follow-ups and revisit trigger: revisit on any provider terms change, on any monetisation, after the legal review, and if any provider objects (comply immediately and set that source to `never`). Add a `docs/` note describing the quarterly review procedure in M0/M2.
