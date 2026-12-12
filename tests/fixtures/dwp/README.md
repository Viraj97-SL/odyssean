# DWP Work Hub fixtures: SYNTHETIC, selectors unverified

These pages are **hand-written, not recorded**. On **2026-12-12** a single polite GET of
`https://www.jobs.service.gov.uk/robots.txt` and one of `https://www.jobs.service.gov.uk/jobs`
(identifying User-Agent, no retries) both answered **HTTP 403** (a GOV.UK "Sorry, there is a
problem with the service" page, 14 KB) to our non-browser User-Agent. We do not disguise the
client, so no real listing page could be recorded and nothing else was requested.

So the markup here (`li.search-result`, `p.employer`, `p.location`, `p.salary`,
`p.closing-date`, `rel="next"`) is an assumption modelled on the fields R-03 lists for the
service (title, employer, location, salary, closing date) and on GOV.UK Design System lists. It is
**not verified against the live site**. A maintainer must check the selectors in
`src/atalanta/connectors/dwp.py` against a real results page (`atalanta sources check dwp_work_hub`)
before relying on this connector; until then it is expected to report `SourceUnavailable` (403) or
`ParseError` (layout not recognised), never wrong data.

| File | Purpose |
|---|---|
| `results_page1.html` | 3 listings and a next-page link |
| `results_page2.html` | 2 listings, one repeated from page 1 (de-duplication), no next link |
| `results_empty.html` | a results list that is present but empty (a real "no jobs" answer) |
| `results_changed_layout.html` | no results list at all (layout change) |

Employers named are invented ("Example ...").
