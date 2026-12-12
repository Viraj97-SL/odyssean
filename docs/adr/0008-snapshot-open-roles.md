# ADR-0008: The weekly snapshot counts open roles, not new postings
- Status: Accepted
- Date: 2026-12-12
- Deciders: Repo maintainer (decided 2026-12-12)
- Related: SPEC-001 (FR-37, FR-38, FR-41, section 10; amended in place); supersedes the fixed total floor of SPEC-001 section 10 that ADR-0002's snapshot design relied on (ADR-0002's source gate is unchanged); docs/plans/notes/T81-yield.md, T81-yield2.md

## Context
The first snapshot design counted NEW postings in the ISO week and refused to publish below a fixed total of 200 (`ODYSSEAN_SNAPSHOT_MIN_TOTAL`). Real data (T81-yield) showed that weekly new UK AI/ML postings are far too few and too noisy for that floor: one real week had about 7 new AI/ML postings from company boards, and aggregators only add depth when their terms allow it. A count of new postings is also sensitive to when a source was first enabled (everything looks new on day one) and to how often a board is polled.

The per-cell rule (a figure from fewer than 20 postings is suppressed, FR-38) already protects small samples. The fixed total floor duplicated it, blocking whole weeks that still had publishable sections.

## Options considered
### Option A: keep new postings and lower the floor
Pros: no semantic change. Cons: the headline stays tiny and volatile; a lower floor only moves the problem.
### Option B: open roles as the base, new postings as a secondary figure, per-cell rule only (chosen)
Pros: a stable, larger population; week-on-week changes compare like with like; the same cell rule governs everything. Cons: the open count depends on lifecycle quality (closure detection), so a methodology note is needed.
### Option C: stock of roles at one instant (week end)
Pros: simple. Cons: loses roles that opened and closed within the week; sensitive to the day of the run.

## Decision
We choose Option B.
1. Base population: canonical postings that were open at any point in the ISO week. A posting is open in a week when it was first seen on or before the week's last day and was not closed before the week's first day. Closure is `closed_at`. Search-window sources (Adzuna, Reed) never set `closed_at`, and a partial fetch closes nothing, so a posting with no `closed_at` is taken to be live until 7 days after `last_seen_at`. Every aggregate (pay, role mix, seniority, work model, location, skills, sponsorship, per-source figures, the trend index and the Mann-Kendall tests) uses this base. The rolling salary median counts each posting once.
2. "New" postings (first published in the week: `posted_at`, or `first_seen_at` when there is none, and open that week) are a secondary headline figure, "N new this week, +x% vs last week", under the same cell rule.
3. The fixed total floor is dropped. `ODYSSEAN_SNAPSHOT_MIN_TOTAL` is deprecated: when set it logs a warning and is ignored. Any figure from fewer than `ODYSSEAN_SNAPSHOT_MIN_CELL` (20) postings stays suppressed. The email and the LinkedIn text render the sections that clear the rule; the email names the sections left out. Publication is refused (exit 3) only when no section clears the cell rule, or for the unchanged policy reasons (source gate, overdue terms review, validation gate).
4. Week-on-week comparisons are open versus open and new versus new.
5. The email methodology says "open roles in the week" and defines "new".

## Consequences
- Positive: weeks with a thin source mix still publish what is sound; the headline is stable; comparisons are like with like.
- Negative / accepted trade-offs: open counts inherit lifecycle error (a missed closure keeps a posting open until the 7-day staleness bound); `closed_at` is cleared when a posting reappears, so a closure that was later reversed is not visible in past weeks; the SnapshotData schema is version 2 and figures are not comparable with snapshots published under the old rule.
- Follow-ups and revisit trigger: if closure detection proves unreliable for a source, revisit the staleness bound (7 days); consider recording lifecycle history so reopened postings keep their past weeks.
