# T81 yield measurement: will a seeded weekly run clear the 200 floor?

Measured 2026-12-12 (ISO week 2026-W50), fresh SQLite, `ODYSSEAN_SNAPSHOT_USE=noncommercial`,
`odyssean db migrate` + `employers seed` (47 added; re-run: 0 added, 47 "already registered", exit 0)
+ `odyssean run` (no `--weekly`, nothing sent). Exit 0, run status `degraded`, 922 s (15.5 min).

## Per source (raw postings -> canonical after dedup; runtime see below)
| source | raw | canonical | canonical in W50 | UK (country GB), all weeks | UK in W50 | AI/ML in W50 |
|---|---|---|---|---|---|---|
| smartrecruiters (3 employers) | 833 | 709 | 129 | 163 | 32 | 4 |
| ashby (26) | 1991 (degraded) | 126 | 18 | 38 | 5 | 0 |
| personio (1) | 63 | 53 | 8 | 4 | 1 | 1 |
| hn_whos_hiring | 18 | 15 | 3 | 15 | 3 | 2 |
| lever (1) | 309 | 7 | 0 | 1 | 0 | 0 |
| workable (2) | 14 | 3 | 0 | 1 | 0 | 0 |
| greenhouse (14) | 0 (FAILED) | 0 | 0 | 0 | 0 | 0 |
| total | 3228 raw (3225 normalised) | 913 | 158 | 222 | 44 | 7 |

AI/ML = role_family in ai_engineer, ml_engineer, data_scientist, research. Across all weeks: 41 AI/ML
canonical postings (15 ai_engineer, 7 ml_engineer, 16 data_scientist, 3 research), 15 of them UK.
843 of 913 are role_family `other`; 20 analyst, 9 data_engineer.

## What the floor counts
`require_sample_floor` -> `included_total` = sum of per-source `rows` for included sources, from
`count_rows_by_source`: canonical, enriched postings whose `coalesce(posted_at, first_seen_at)` falls in
the report week. So the floor counts postings POSTED in the week (the vendor's posted date, else first
seen), not open postings and not "new to our DB". Consequences:
- The first run is NOT inflated by the backlog: the 913 canonical postings spread over 2024-02 onwards;
  only 158 are dated W50. Later weeks look the same (W49 164, W48 ~164 using our own bucketing).
- A seeded weekly run therefore gives about 160 per week, below 200, and not by a rounding margin
  (about 21% short). Not all of the 158 are necessarily in snapshot-eligible sources (lever/workable
  contribute 0 either way); noncommercial use was set, so everything above was counted.
- Open postings (not week-bound) would be 913 (UK 222), which clears 200 on day one.
- Small-cell suppression (min cell 20) also bites: only 7 AI/ML postings in the week, 44 UK. The
  headline AI/ML cuts of the snapshot would be almost entirely suppressed even if the total passed.

## Why it took 15 minutes
Per-source timings are NOT in the run report (only a total, 922 s, and no per-source duration in
`source_status`). That is a gap worth a ticket. From the HTTP cache: 865 responses in about 888 s, i.e.
one request per second overall, with sources running concurrently. smartrecruiters has a 60 req/min
limit (`ats/smartrecruiters.py`) and 833 postings; the other vendors are 30 req/min. ~830 per-posting
detail fetches at 60/min is about 830 s, which matches the whole run, so SmartRecruiters detail
fetching is the critical path. No retry storms were visible (retry log lines absent; the two failures
are deterministic). So: pacing x detail fetches, not retries. Later weeks refetch the same boards, so
without a detail cache expect the same ~15 min each week (the http_cache may help, not verified).

## Defects found on the way (these cost yield)
1. Greenhouse source FAILED outright: `ParseError: response larger than 10485760 bytes:
   boards-api.greenhouse.io/v1/boards/anthropic/jobs`. One oversize board fails the whole source, so all
   14 greenhouse employers contribute 0. Likewise ashby is `degraded` after `openai` exceeded 10 MB
   (1991 postings, 16 pages, `complete: false`). Fix candidates: skip-and-flag the oversize board (like a
   404) instead of failing the source, or raise `max_response_bytes` for these hosts. This alone
   recovers up to 14 of 47 employers (30%).
2. Ashby/Lever hosted-page checks log "HEAD is not supported through the shared client" for every
   board (noise, and the check is effectively not running).
3. Dedup collapses heavily: ashby 1991 -> 126, lever 309 -> 7, overall 3225 -> 913 (2312 merged).
   Possibly legitimate (one employer posting the same role in many cities), possibly over-merging;
   it is the biggest single lever on the count and deserves a spot check before changing anything else.
4. 454 of 709 SmartRecruiters canonical postings have no country, so the UK count is a lower bound.

## Options (numbers are estimates from this one run)
A. Fix the 10 MB failure (defect 1). Recovers Greenhouse (14 boards incl. Anthropic) and the rest of
   OpenAI. Unknown size; weekly yield today is ~3.4 canonical per employer, but it is dominated by
   SmartRecruiters (129 from 3 employers = 43 each); the 29 from the other 35 working employers is about
   0.8 each. If the Greenhouse boards look like the Ashby ones, expect +10 to +25 per week: helpful,
   not enough alone (need +42).
B. More seed employers. Need +42/week. With typical Ashby/Greenhouse boards at ~1 per employer per
   week after dedup, that is about 40 to 50 more employers (roughly doubling the list); with
   SmartRecruiters-sized employers (~40 each), 1 or 2. Employer size matters far more than count: prefer
   large UK-hiring employers on SmartRecruiters/Workday-like boards. UK AI/ML would still be single digits.
C. Enable Adzuna and Reed (opt-in; keys exist in Railway). Aggregators return hundreds of UK postings
   per week for AI/ML/data queries, so they would clear 200 and fix the thin AI/ML and UK cells in one
   step. Unmeasured here (no keys locally), so confirm the per-run result caps and the snapshot licensing
   gate (aggregate_noncommercial vs aggregate_ok) before relying on it.
D. Count open postings instead of posted-in-week. 913 total, 222 UK: clears the floor, but changes the
   meaning of the headline ("hiring in the week" becomes "open in the week") and needs lifecycle data
   to be trustworthy. Changes SPEC-001 FR semantics: needs an ADR.
E. Lower the floor. 158 against 200 would need MIN_TOTAL <= ~150 and the figure is a statistical
   choice from SPEC-001/ADR-0002: needs an ADR; not recommended, since cell suppression is already the
   binding constraint (7 AI/ML postings).

Recommendation: A first (a plain bug, cheap), then C (the only option that fixes volume and AI/ML/UK
cell sizes), with B as a supplement; treat D and E as last resorts requiring an ADR. Re-measure after A
and C. Also add per-source duration to the run report so runtime is attributable without inference.
