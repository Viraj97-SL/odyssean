# ADR-0003: ATS connector library (`ats-scrapers`)
- Status: Accepted
- Date: 2026-12-12
- Deciders: Repo maintainer
- Related: SPEC-001 (FR-3, FR-6, FR-7, FR-14, AC-6, AC-7); PLAN-001; R-02 section 1 and Lessons; R-03 section 2.2; R-00 open question 3; THREAT_MODEL T-30, T-25, 7.2

## Context
SPEC-001 needs default-on connectors for the Greenhouse, Lever and Ashby public job-board endpoints (P0) and SmartRecruiters, Workable and Personio (P1). R-02 recommended adopting `ats-scrapers` behind our own connector interface; R-00 flagged it as young and part of a commercial product. The maintainer decided on 2026-12-12 to adopt it behind our own `Connector` interface so it can be swapped for first-party connectors, subject to verification: if it did not exist under that name, was not MIT/Apache/BSD, or looked abandoned, the ADR would be "rejected, first-party connectors".

## Verification evidence (2026-12-12)
Method: `curl https://pypi.org/pypi/ats-scrapers/json`, `gh repo view kalil0321/ats-scrapers` and the GitHub API, and reading a shallow clone of the repo (not installed, not executed, not run against live endpoints). Findings are from metadata and source reading only.

| Check | Result |
|---|---|
| PyPI name | `ats-scrapers` (import name `ats_scrapers`); exists |
| Latest version | 0.4.0, uploaded 2026-11-19; earlier 0.1.0 and 0.2.0 (2026-07-22), 0.3.0 (2026-09-02); Development Status: Beta; typed (`py.typed`) |
| Licence | MIT (PyPI metadata, repo licence file, GitHub licence detection). The hosted dataset is separately CC0; we do not use it |
| Repo | `kalil0321/ats-scrapers`, created 2025-10-28, not archived, 229 stars, 6 contributors, 14 open issues, latest commit 2026-12-11 (PR numbers around #636 show steady activity), GitHub release v0.4.0 |
| Python | `>=3.11.5`; compatible with our 3.12 |
| Supported ATSs | Scraper modules present in source for Greenhouse, Lever, Ashby, SmartRecruiters, Workable and Personio (all six default-on ATSs), plus dozens more (README lists Workday, iCIMS, Teamtailor, Recruitee and others) |
| Base dependencies | `httpx>=0.27`, `pydantic>=2.6`, `pandas>=2.0` |
| Maintenance posture | Single dominant maintainer; part of a commercial product (Stapply: hosted Jobs API and dataset); recent releases are roughly every 1 to 3 months |

Findings that change how we may use it:
1. **pandas is a mandatory transitive dependency.** The package `__init__` imports a client module that imports pandas, so even the HTTP scrapers pull it in. This is heavy for a "light, no paid keys" install (NFR-6).
2. **Stealth tooling sits behind its extras.** The `scrapers` and `all` extras pull in `cloakbrowser` (stealth-patched Chromium) and `httpcloak` (TLS and HTTP/2 impersonation). Our policy bans anti-detect browsers and stealth plugins (CLAUDE.md, THREAT_MODEL 7.2). The base install does not include them, and without `httpcloak` the library's 403/406 escalation simply raises.
3. **It has an injection point for transport.** Scrapers accept a `transport` (an `httpx.AsyncBaseTransport`) and a `proxy` argument. When a transport is given, the fetcher uses the plain httpx engine and never escalates to `httpcloak`. This lets us route every request through our shared HTTP client (FR-14: identifying User-Agent, rate limit, `Retry-After`, conditional requests, size and time limits).
4. **It reads `ATS_SCRAPERS_PROXY` (and a legacy `PROXY`) from the environment** unless `proxy=""` is passed. A user's stray proxy variable would silently change our traffic.
5. **It swallows some errors by design** (for example a cosmetic board-name lookup); and its own User-Agent names the library. Our adapter must map failures to our typed errors (FR-3) and apply the empty-board sanity check (SPEC-001 section 9).
6. **Not verified:** behaviour against live endpoints today; that its Job model preserves every field AC-6 requires (Lever `workplaceType`, Ashby compensation and `isRemote`); parse quality for UK postings; the security of its transitive dependencies. These are checked by our own recorded-fixture contract tests, not assumed.

## Options considered
### Option A: Adopt `ats-scrapers` behind our `Connector` interface (chosen)
- Pros: six default-on ATSs and many later ones from one maintained code base; maintainers chase endpoint changes; MIT; recent activity; transport injection lets us keep our policy controls; fastest route to FR-6 and FR-7.
- Cons: young and single-maintainer, commercial backer (open-core drift risk); mandatory pandas; extras we must never install; its schema and error behaviour are not ours; a supply-chain surface.
- Cost: low to start, an adapter layer plus contract tests. Risk: library breaks or stalls; mitigated by pin, tests and swap triggers.

### Option B: First-party connectors for the six ATSs
- Pros: no third-party code in the request path; typed errors and policy built in; no pandas; full control of fields.
- Cons: more code to write and maintain (about 100 to 200 lines per ATS plus fixtures, and chasing endpoint changes ourselves); slower to M2.
- Cost: moderate engineering, ongoing. Risk: low technically; delays delivery. This is the fallback and the swap target.

### Option C: Vendor (copy) the needed scraper modules into our repo
- Pros: no dependency, no pandas; MIT permits it with notice.
- Cons: we own the maintenance without the upstream's fixes; licence notices and drift to track.
- Cost: moderate. Risk: stale copies.

### Option D: Use the hosted Stapply Parquet dataset or Jobs API instead of fetching ourselves
- Pros: no fetching at all.
- Cons: a third-party service dependency and its terms; data freshness and coverage are theirs; the underlying posting text remains the employers' copyright (R-02); our per-source policy and PII strip would be applied after someone else's collection. Rejected.

## Decision
We adopt **Option A**, under these binding conditions, with Option B as the documented fallback:
1. Our own `Connector` interface and `RawPosting` model are the contract. The library is used only inside adapter classes in `connectors/ats/`; no `ats_scrapers` type crosses the connector boundary.
2. Pin exactly `ats-scrapers==0.4.0` with a hash in the lockfile; upgrades are deliberate PRs that re-run the contract tests.
3. Install the base package only. Never install the `scrapers`, `all`, `cloud-browser` or `parquet` extras. A CI check fails if `cloakbrowser`, `httpcloak` or `playwright` (via this library) appear in the environment.
4. Always construct scrapers with `proxy=""` and our own `transport` that delegates to the shared HTTP client, so FR-14 and the declared-host list apply. We never use its `Client`, manifest or hosted dataset functions.
5. Our contract tests use our own recorded, sanitised fixtures (AC-6, AC-7), not the library's, and assert pagination, structured salary and workplace fields, and typed failure behaviour.
6. SmartRecruiters, Workable and Personio are P1: ship only those whose fixtures pass; otherwise write first-party.

Swap triggers (move that ATS, or all, to first-party): no release for 6 months; licence change; an unfixed parse bug affecting a default-on ATS for more than 30 days; a security advisory against it or a transitive dependency we cannot patch; the library requiring a stealth extra for a default-on ATS; or pandas weight judged unacceptable after measuring install size (the first-party route removes it). Because Greenhouse, Lever and Ashby are simple documented JSON endpoints, the expected swap cost is low (about a day each).

## Consequences
- Positive: P0 and P1 connectors land sooner; an easy swap path because only adapters touch the library.
- Negative / accepted trade-offs: pandas enters the base install; a pinned, young dependency to monitor; adapter code that mirrors fields the library already maps.
- Follow-ups and revisit trigger: measure install size and import time with and without it in M0; review at each quarterly ToS review (also checks release cadence); revisit if swap triggers fire. This ADR records unverified points (item 6 above); the contract tests are the check.
