# Synthetic fixtures (pre-publication clean-up)

CHANGELOG: Replaced recorded third-party postings (ATS, Hacker News, sponsor register, ONS) in `tests/fixtures/` with synthetic fixtures of the same shapes.

## Why

A pre-release scan found real recorded job postings from named employers, real Hacker News comments, real sponsor-register organisation names and real ONS values under `tests/fixtures/`. The constitution requires synthetic data only, and redistributing that text is a copyright risk.

## What was replaced (same paths, same formats)

| Path | Now |
|---|---|
| `tests/fixtures/ats/greenhouse/board_jobs.json` | Larkspur AI, 3 postings |
| `tests/fixtures/ats/lever/postings.json` | Marlowe Systems, 2 London postings |
| `tests/fixtures/ats/lever/postings_with_pay.json` | Fernhill Software, 3 postings (EUR, USD, none) |
| `tests/fixtures/ats/ashby/job_board.json`, `job_board_with_pay.json` | Quillbrook Audio, Halyard Payments |
| `tests/fixtures/ats/smartrecruiters/*.json` | Cobalt Harbour (ids and file names kept) |
| `tests/fixtures/ats/workable/widget_account.json` | Tidewater Learning |
| `tests/fixtures/ats/personio/feed_*.xml` | Northwind Robotics |
| `tests/fixtures/hn/*.json` | invented companies and comments; synthetic PII kept for the strip test |
| `tests/fixtures/sponsor_register/register_sample.csv`, `publication_page*.html` | 20 invented organisations; placeholder asset id |
| `tests/fixtures/ons/ap2y_lms.json` | same structure, invented values |
| READMEs / SOURCE.md in those folders | now say "synthetic, written for this project" |

Kept from reality because tests need them and they carry no content: vendor API hostnames, the generic HN thread titles, the HN thread/story ids, and the Lever/Ashby/SmartRecruiters/Workable field names and quirks (500-character cuts, double-escaped Greenhouse HTML, non-breaking spaces, CDATA, empty compensation, hidden/country-only locations, trailing-space titles, UK and unicode locations).

Not touched: `tests/fixtures/{aggregators,dwp,llm}` (already synthetic), `tests/fixtures/apply/**` and `docs/evals/**` (already synthetic on the SPEC-003 and SPEC-001 branches; provenance notes checked).

## Assertion changes (real fact -> synthetic equivalent)

- Greenhouse: employer `Anthropic`/`anthropic` -> `Larkspur AI`/`larkspur` (also in the CLI/e2e `employers add` calls).
- Lever: titles, team (`Applied Research`), salary figures (EUR 84,000 to 132,000; USD 231,000 to 289,000), slug `marlowe`, host `jobs.lever.test`.
- Ashby: salary ranges (88,000 to 121,000 and 66,000 to 92,000 GBP), title `Client Support Associate - London`, host `jobs.ashby.test`.
- Personio: employer `Northwind Robotics`/`northwind`, ids 7100201+, title, department, tenant host `northwind.jobs.personio.de`, and the `impact at Northwind` phrase.
- SmartRecruiters: employer `Cobalt Harbour`/`cobalt-harbour`, title, URL prefix. Workable: employer `Tidewater Learning`/`tidewater`, shortcodes, titles, URLs.
- HN: companies `Lumenfield` and `Tern Aerial`, first comment id 50716901 (source URL).
- Sponsor register: organisation names and the placeholder asset URL (`CSV_URL` in two tests).
- ONS: latest monthly value 690.0 -> 640.0.
- No count assertion changed (3, 2, 3, 2, 3, 20 rows stay the same).

## Git history

The old blobs are still in history on every branch. The complete list of blob ids (every historical version, all refs) is kept outside the repo for `git filter-repo --strip-blobs-with-ids`; its path list is `real-fixture-paths.txt`. The history rewrite has NOT been done. Also removed: an absolute local path (user name) in `docs/plans/notes/T81.md`; no other tracked file on this branch, SPEC-002, SPEC-003 or main contains one.

## Follow-ups

- Run the history rewrite, then delete the old blobs from remotes before the repo goes public.
- `src/odyssean/seed/employer_seed.csv` and research docs name real employers as ATS board slugs; that is product data, not recorded content, but review it for licensing before release.
