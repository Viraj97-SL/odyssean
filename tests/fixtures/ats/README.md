# ATS payload fixtures (SYNTHETIC)

These files are **synthetic, written for this project**. They are not recordings: every employer,
role, description, id and URL is invented. The shapes follow what each vendor's public job-board
endpoint returns (field names, nesting, escaping and oddities), so the connectors are tested
against realistic structure without redistributing anyone's text. Employers are fictional, URLs
use `.test` or `.example` hosts (except the vendor API hosts the connectors must declare), and no
real person, e-mail address or phone number appears.

Quirks kept on purpose (tests rely on them): descriptions cut to 500 characters so they end
mid-sentence, double-escaped HTML in Greenhouse `content`, non-breaking spaces in Lever plain
text, `salaryRange` present on some Lever postings and absent on others, Ashby
`compensationTiers` with salary and equity components in either order, an Ashby board where
`compensation` is present but empty, an Ashby posting with `isRemote` true and `workplaceType`
Hybrid, a Greenhouse multi-location string, a trailing space in a title, SmartRecruiters listing
plus per-posting details, a Workable country-only and a hidden-location posting, Personio CDATA
bodies and a default-language feed with empty `<jobDescriptions>`.

| File | Fictional employer | Notes |
|---|---|---|
| `greenhouse/board_jobs.json` | Larkspur AI | 3 postings, `meta.total` 3. |
| `lever/postings.json` | Marlowe Systems | 2 London postings (hybrid, onsite), no pay. |
| `lever/postings_with_pay.json` | Fernhill Software | 3 postings; two with `salaryRange` (EUR, USD, `per-year-salary`), one remote without. |
| `ashby/job_board.json` | Quillbrook Audio | 2 postings, empty `compensation`, secondary locations. |
| `ashby/job_board_with_pay.json` | Halyard Payments | 3 London postings with GBP `compensationTiers`. |
| `smartrecruiters/` | Cobalt Harbour | listing plus two detail files (`posting_<id>.json`). |
| `workable/widget_account.json` | Tidewater Learning | 3 postings (city, hidden location, country-only). |
| `personio/` | Northwind Robotics | `feed_en.xml` (3 positions) and `feed_default_language.xml` (1, no descriptions). |

The original recordings were removed from the repository before it was made public (see
`docs/plans/notes/synthetic-fixtures.md`). To model a new vendor shape, write a new synthetic file
by hand from the vendor's documentation; never commit a recording of a real employer's postings.
