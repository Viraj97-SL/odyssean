# Aggregator API fixtures (SYNTHETIC)

These files are **synthetic**. They were written by hand from the documented response formats of
the Adzuna search API (https://developer.adzuna.com/docs/search) and the Reed job-seeker API
(https://www.reed.co.uk/developers/jobseeker), as summarised in R-03 section 2.1. They are not
recorded responses: no live call was made, because both APIs need the user's own key and the
terms limit reuse of their data. Companies, ids, URLs and text are invented (ids 9000001+ and
8000001+, "Example", "Sample", "Placeholder" names). Each file carries a `__SYNTHETIC__` marker
(Adzuna's `__CLASS__` keys mirror the real API's habit of including them).

| File | Shape covered |
|---|---|
| `adzuna/search_page1.json` | advertised salary; a predicted salary (`salary_is_predicted` "1"); no salary and no contract fields |
| `reed/search.json` | advertised salary; hidden salary (0 and null); `externalUrl`; a result with no `expirationDate` |

Reed's search-result field list is from the docs page; whether a `salaryType` or period field is
returned is unverified, so none is modelled. Replace these with sanitised recordings (the
`tests/fixtures/ats/README.md` procedure) when a maintainer holds a key, and update this file.
