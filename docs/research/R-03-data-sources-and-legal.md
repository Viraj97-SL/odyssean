# R-03: Data Sources, ATS Endpoints, Employer Discovery and Legal/ToS Constraints

- **Date:** 2026-12-12
- **Status:** Research note (input to source policy and connector ADRs)
- **Overall confidence:** MEDIUM. Endpoint shapes for the major ATS boards (Greenhouse, Lever, Ashby) and the key legal texts (LinkedIn, Indeed and DWP Work Hub terms, RFC 9309, ICO, Companies House) come from primary documents fetched on 2026-12-12: HIGH confidence. Rate limits, licence terms for several aggregators (Jooble, Careerjet, The Muse, Reed), and undocumented endpoints (Workday CXS, Workable widget, Teamtailor RSS) rely on third-party write-ups or could not be verified: LOW to MEDIUM confidence. Each such item is flagged inline.
- **Not legal advice.** This note is engineering research by a non-lawyer. It summarises public sources so the project can make sensible defaults. Before any commercial use, or before publishing derived datasets at scale, maintainers and users should get advice from a qualified UK solicitor.

Notation: `[Sn]` cites the numbered list in **Sources**. **(Inference)** marks reasoning that goes beyond what a source says. **(Unverified)** marks claims that rest only on secondary or third-party sources.

---

## 1. Executive summary

1. **The safest high-value sources are the public ATS job-board endpoints.** Greenhouse, Lever and Ashby publish documented, unauthenticated read APIs built so that third parties can show an employer's jobs. Ashby and Lever return structured compensation and workplace type [S11][S12][S13]. Lever's docs say plainly that published postings "are publicly viewable" and "may be scraped by third parties" [S12]. SmartRecruiters, Personio and Workable have documented or semi-documented public feeds [S15][S16][S18]. Recruitee will **require a Careers Site token from 10 Feb 2027** [S19]. Workday's CXS endpoint is undocumented and fragile [S20]. **Recommendation:** make ATS boards the backbone, default-on, for an employer list that the user curates or that the tool discovers.
2. **Aggregator APIs are usable for personal job search but restrict publishing and commercial use.** Adzuna's terms allow personal job searches, publishing ads with an "Adzuna" attribution, and personal or academic research. "Commercial analysis, resale of data" needs written agreement. Trial data may not be reused in aggregations such as vacancy counts or average salaries without consent [S1]. Reed's jobseeker API is documented, but no usage terms or rate limits appear on the page [S5]. DWP's new **Work Hub** (the successor to Find a Job at `jobs.service.gov.uk`) allows "reasonable use of computer tools to copy or scrape information", requires DWP attribution for large-scale data use, and bars use "for business or commercial purposes" [S6]. **Recommendation:** each user uses their own key for personal use. The public weekly snapshot shows aggregates only, attributed, with no raw ads republished.
3. **LinkedIn and Indeed should be off by default and must never be targets for automated applying.** LinkedIn's User Agreement (effective 3 Nov 2025) bans crawlers, browser plugins and "bots or other unauthorized automated methods" [S23]. LinkedIn has kept up enforcement: hiQ ended with a $500k consent judgment and a permanent injunction in 2022 [S24], Proxycurl in 2025 with deletion and an injunction [S25], and ProAPIs was sued in Oct 2025 [S26]. Indeed's UK terms (updated 29 Sep 2026) prohibit "any automation, scripting, or bots to automate the Indeed Apply process" outside Indeed's own tooling [S22]. Indeed's old Publisher search API is retired (Unverified as to the exact date) [S21]. The existing `linkedin_proxy`/`indeed_proxy`/`wellfound` connectors only read search-engine results through Tavily/SerpAPI and never touch those sites directly. That is lower risk, but it is still opt-in only.
4. **Third parties cannot submit applications through the ATS APIs.** The Greenhouse POST needs the *employer's* secret Job Board key [S11]. Lever apply needs a key that "a Super Admin of your account can generate" [S12]. Ashby `applicationForm.submit` needs an employer API key with `candidatesWrite` [S14]. Assisted apply therefore has to mean **pre-filling the public web form in the user's own browser session, with the user doing the final click**.
5. **Employer discovery:** the Home Office sponsor register (CSV, updated most working days, 11 Dec 2026 at time of writing) [S36], Companies House advanced search by SIC code (600 requests per 5 min) [S35], DSIT's AI sector study for sizing [S41], yc-oss JSON for YC companies [S45], and ATS-domain enumeration via the Common Crawl CDX index [S43]. Dealroom, Beauhurst and Crunchbase are paid or licence-restricted. Do not bundle them.
6. **UK law, in brief.** The Computer Misuse Act risk from fetching *public* pages is low, but it rises if the tool bypasses logins, blocks or technical controls. This is untested in UK courts [S28][S29]. UK database right protects UK-made job-board databases against extraction of a "substantial part" [S30]. The s29A TDM exception covers only *non-commercial research* [S31]. UK GDPR applies to recruiter names and emails in ads. The ICO treats web scraping of personal data as high-risk and expects data minimisation [S32]. Robots.txt "is not a form of access authorization" under RFC 9309, but it is the accepted norm, and the tool should honour it [S34].
7. **Skills taxonomy:** use **ESCO** (free reuse "for any purpose", commercial included) [S37] and/or **O\*NET** (CC BY 4.0) [S38]. Treat **Lightcast Open Skills** as attribution-required, with commercial or production use needing a licence [S39].

---

## 2. Source catalogue

Legend for **Rec.**: **ON** = default-on; **OPT** = opt-in (user supplies key or explicitly enables); **AVOID** = do not ship a connector, or ship disabled with a warning.

### 2.1 Job aggregators and government sources

| Source | Type | Auth | Rate limit | ToS for our use | Fields | Rec. |
|---|---|---|---|---|---|---|
| **Adzuna** `api.adzuna.com/v1/api/jobs/gb/search/{page}` | Official API | `app_id`+`app_key` (free self-serve) [S1] | Quotas shown in the user's account and may vary [S1]. Third-party sources say about 25/min and 250/day by default (Unverified) [S4] | Personal job search, publishing ads with an "Adzuna" logo or link, and research with credit are allowed. "Commercial analysis, resale of data" needs written agreement. A commercial 14-day trial cannot feed ongoing aggregates. Multiple accounts per person count as misuse [S1]. A G-Cloud copy of the terms (Jan 2026) lists narrower permitted uses [S3] | title, description snippet, location + area hierarchy, salary min/max (incl. predicted), category, contract type/time, company, created, redirect URL | **OPT** (user's own key; personal use) |
| **Adzuna history / histogram** `/jobs/gb/history`, `/jobs/gb/histogram` | Official API | same | same | Same terms. The research-use attribution requirement applies to market context [S1][S2] | monthly mean advertised salary by category/location; current salary distribution | **OPT** (feeds the weekly snapshot with attribution) |
| **Reed** `reed.co.uk/api/1.0/search`, `/jobs/{id}` | Official API | Basic auth, key as username [S5] | Not stated on the page [S5]. A third-party claim of 1,000/day is Unverified | No terms text on the docs page [S5]. Contact Reed before publishing anything derived | title, employer, description, location, min/max salary (hidden if the advertiser hides it), contract/job type, expiry, external URL [S5] | **OPT** (user's own key) |
| **DWP Work Hub** (successor to Find a Job) `jobs.service.gov.uk/jobs` | Gov website (no public API found) | none | "DWP may cap usage" [S6] | "We allow reasonable use of computer tools to copy or scrape information." Large-scale use must be attributed to DWP. Output is "for your own personal use", and use "for business or commercial purposes" is barred [S6]. Footer says OGL v3.0 [S6] (the conflict with the commercial bar is unresolved; inference: the more specific ToU governs) | HTML listing: title, employer, location, salary, closing date | **ON** for personal search at low rate. Report aggregates with "Source: DWP" |
| **Jooble** `jooble.org/api/{key}` (POST) | Partner API | Key via form (name, website, phone) [S8] | Not published | API is for "webmasters of an internet portal" to show results on their site [S8]. Site terms bar bots and republication (seen only in search snippets; Unverified) [S8] | title, snippet, location, salary string, source, link | **AVOID** for now (publisher-oriented; terms not obtainable) |
| **Careerjet** `search.api.careerjet.net/v4/query` | Partner API | Basic auth with a per-publisher-site key [S9] | Not stated | Every call must include the **end user's IP and user-agent** [S9], so it is designed for live display on a publisher site, not batch collection (inference) | title, company, location, salary, snippet, date, URL | **AVOID** (model doesn't fit a batch pipeline) |
| **The Muse** `themuse.com/api/public/jobs` | Public API | optional key | 500/h without a key, 3,600/h with one (Unverified) [S10] | Terms not retrieved | title, company, locations, levels, categories, HTML contents | **OPT** (low UK coverage; inference) |
| **Indeed** | Website | n/a | n/a | Publisher search API retired [S21]. Indeed Apply automation prohibited [S22] | n/a | **AVOID** direct. The existing SerpAPI proxy is **OPT** |
| **LinkedIn** | Website | n/a | n/a | §8.2 bans scraping, crawlers, plugins and bots [S23]. Active litigation [S24][S25][S26] | n/a | **AVOID** direct. The existing Tavily proxy is **OPT**, link-out only |
| **Wellfound** | Website | n/a | n/a | Terms not reviewed in this note. The current connector uses Tavily search only | n/a | **OPT** (search-proxy only) |
| **HN "Who is hiring"** `hn.algolia.com/api/v1/search_by_date` | Public API | none [S44] | Not documented. 10k/h is a third-party figure (Unverified) [S44] | Comments are user posts and often contain the poster's name or email. Treat as personal data | free text (company, location, remote, salary sometimes) | **ON** (strip emails/handles on ingest) |
| **Recruiter boards / funding news** | Varied websites | n/a | n/a | Per-site ToS, not reviewed individually | varied | **OPT** with a robots.txt check |

### 2.2 ATS public job-board endpoints

| ATS | Endpoint pattern | Auth (read) | Rate limit | ToS / posture | Fields of note | Rec. |
|---|---|---|---|---|---|---|
| **Greenhouse** | `GET boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true`; `GET .../jobs/{id}?questions=true&pay_transparency=true` | None. "Only the application submission endpoint" needs Basic Auth [S11] | "Requests may be rate limited for security and traffic reasons" [S11] | Public API designed for employers' own and third-party careers pages. No separate developer ToS found (gap) | title, location, offices, departments, full HTML content, `pay_input_ranges` (per-job only), application `questions` schema [S11] | **ON** |
| **Lever** | `GET api.lever.co/v0/postings/{site}?mode=json&skip&limit` (EU: `api.eu.lever.co`) | None [S12] | Read limit not stated. Apply has 2 POST/s [S12] | Published postings "are publicly viewable … may be scraped by third parties". Not built for full-text search [S12] | `salaryRange{currency,interval,min,max}`, `workplaceType` (on-site/remote/hybrid), `categories.location`, `allLocations`, `descriptionPlain` [S12] | **ON** |
| **Ashby** | `GET api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true` | None stated [S13] | Not stated | Documented for building custom careers pages [S13] | `location`, `secondaryLocations`, `workplaceType`, `isRemote`, `compensation` tiers, `descriptionHtml/Plain`, `applyUrl` [S13] | **ON** |
| **SmartRecruiters** | `GET api.smartrecruiters.com/v1/companies/{id}/postings?offset&limit&country&city` | Public postings readable without a key according to customer docs. The Posting API page says "API Key" only (conflict) [S16] | Not stated | Public data endpoint [S16] | location (city/country/remote), department, function, experience level, job ad sections | **ON** (verify live) |
| **Workable** | `GET www.workable.com/api/accounts/{subdomain}?details=true` (redirects to `apply.workable.com/api/v1/widget/accounts/{sub}`) | None [S15] | Unpublished (Unverified) | Widget endpoint for careers pages. The authenticated SPI v3 is employer-only [S15] | title, location, department, shortcode, URL, description with `details=true`. Usually **no salary** (Unverified) | **ON** |
| **Teamtailor** | Official `api.teamtailor.com/v1/jobs` needs the company's token [S17]. Public `{company}.teamtailor.com/jobs.rss` (Unverified) | Token (official) / none (RSS) | Not stated | Official API is employer-keyed. RSS is a public feed companies can switch off | title, location, department, remote status (RSS fields vary) | **OPT** (RSS only) |
| **Personio** | `GET {company}.jobs.personio.de/xml?language=en` | None [S18] | Not stated | Public XML feed "for the company career site", German by default [S18] | position name, office, department, employment type, seniority, schedule, job descriptions | **ON** |
| **Recruitee** | `GET {company}.recruitee.com/api/offers/` | Today: none (Unverified). From **10 Feb 2027**, `X-Careers-Sites-Token` is required or 401 [S19] | Legacy endpoint returns 1000 per page | Careers Site API, marked legacy [S19] | title, location, remote, salary (if set), description, department | **OPT** (breaking change due) |
| **Workday** | `POST {tenant}.wd{n}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs` body `{appliedFacets,limit<=20,offset,searchText}` | None (undocumented) [S20] | Page size capped at 20. Totals unreliable after page 1 [S20] | **Undocumented internal endpoint** behind the public careers site. Workday publishes no third-party terms for it (gap) | title, location text, posted-on, externalPath. Usually no salary [S20] | **OPT** (fragile; respect robots.txt; low rate) |

### 2.3 Employer discovery and market-context sources

| Source | Type | Auth | Rate limit | Licence / ToS | Use | Rec. |
|---|---|---|---|---|---|---|
| **Home Office Register of licensed sponsors: workers** | Gov CSV (~10 MB) | none | n/a | GOV.UK publication. Licence statement not seen in the fetched portion (GOV.UK default is OGL v3.0; Unverified) [S36] | sponsor flag + discovery seed | **ON** |
| **Companies House Public Data API** `/advanced-search/companies?sic_codes=62012,72190&location=london` | Gov API | free key | **600 requests / 5 min**, then 429 [S35] | Companies House developer guidelines [S35] | SIC-based discovery, company status, address | **OPT** (user's own key) |
| **ESCO** | EU taxonomy | none | n/a | Reusable "for any purpose and by any interested party free of charge" under Decision 2011/833/EU [S37] | skills normalisation | **ON** (bundle with attribution) |
| **O\*NET database** | US taxonomy | none | n/a | **CC BY 4.0**. Must cite the version ("O\*NET 30.x Database") and follow trademark rules [S38] | skills/occupation crosswalk | **ON** (bundle with attribution) |
| **Lightcast Open Skills** | Taxonomy/API | OAuth (free tier) | Free tier about 50 extraction calls/month [S39] | Free with attribution under the Open Terms. "For-profit or production use cases" need a commercial licence [S39] | skill IDs | **OPT** (user's own account, not bundled) |
| **ONS Vacancy Survey (X06, VACS02)** | Official statistics | none | n/a | OGL (ONS standard; not re-verified here) | macro vacancy context by industry | **ON** |
| **ONS online job adverts (Adzuna-based, weekly; Textkernel, monthly)** | Official statistics in development | none | n/a | OGL (ONS standard) [S40] | weekly advert index for trend context | **ON** |
| **DSIT AI sector study 2024/2025** | Gov report | none | n/a | GOV.UK. 2024 study: about 5,800 AI firms, 86,139 AI employment. 2025 study: 10,488 firms, about 130,400 employment (partly a coverage effect) [S41] | narrative context | **ON** (cite) |
| **Tech Nation Future Fifty** | Programme lists | none | n/a | Web pages. Run under Founders Forum since 2024 [S42] | seed list of scale-ups | **OPT** (manual seed) |
| **yc-oss/api** (YC companies JSON) | Community mirror | none | n/a | Unofficial mirror built from YC's Algolia index [S45]. Not an official YC product | discovery of YC companies with UK locations | **OPT** |
| **Common Crawl CDX index** | Open web index | none | Be polite; paginated [S43] | Common Crawl terms of use not fetched in this research (gap) | enumerate `boards.greenhouse.io/*`, `jobs.lever.co/*`, `jobs.ashbyhq.com/*` slugs | **OPT** (one-off discovery job) |
| **Dealroom / Beauhurst / Crunchbase** | Commercial databases | paid | n/a | Licence-restricted. Not researched in depth. Bundling their data in an OSS repo is almost certainly prohibited (inference) | n/a | **AVOID** (users may plug in their own licensed export) |

---

## 3. ATS application submission findings

| ATS | Programmatic submit exists? | Whose credential? | Usable by our tool on a user's behalf? |
|---|---|---|---|
| Greenhouse | Yes: `POST boards-api.greenhouse.io/v1/boards/{token}/jobs/{id}`, multipart, Basic Auth [S11] | The **employer's** Job Board API key, "found on the API Credentials page". Greenhouse warns a direct browser post "would reveal your secret key", so it must be proxied by the employer's own server [S11] | **No.** We cannot get the key legitimately |
| Lever | Yes: `POST /v0/postings/{site}/{id}?key=APIKEY`. Name and email required. 2 POST/s, 429 on excess [S12] | Key "a Super Admin of your account can generate" [S12]. Lever calls its hosted form "best practice" [S12] | **No** |
| Ashby | Yes: `POST api.ashbyhq.com/applicationForm.submit`, multipart, needs the `candidatesWrite` permission [S14] | The employer's API key [S14] | **No** |
| Teamtailor | A partner "direct apply" programme exists for job boards [S17] | Requires a Teamtailor partnership (inference from the partner-docs URL; not read in full) | Only through a formal partnership |
| SmartRecruiters / Workable / Workday / Recruitee | Recruitee documents `/offers/:slug/candidates` on the Careers Site API, which will need a company token [S19]. Workable SPI is token-based [S15]. Others not researched | Employer | **No** (Unverified for SmartRecruiters) |
| Indeed Apply / LinkedIn Easy Apply | n/a | n/a | **Prohibited by terms** [S22][S23] |

**Implications for assisted apply (inference, design guidance):**

1. **Use the public form only.** The tool opens the job's public `applyUrl`/`absolute_url` in a browser the user controls, such as Playwright running headed. It pre-fills fields from the user's profile and tailored CV, and uses the Greenhouse `questions=true` schema to map fields in advance [S11]. The **user reviews and clicks Submit**. The tool must never submit on its own.
2. **No CAPTCHA solving and no fingerprint evasion.** Defeating anti-bot controls is the clearest route to "unauthorised access" arguments under the CMA [S29], and it breaches most terms.
3. **Per-domain allowlist.** Ship with only first-party ATS hosts enabled (`boards.greenhouse.io`, `job-boards.greenhouse.io`, `jobs.lever.co`, `jobs.ashbyhq.com`, `apply.workable.com`, `*.myworkdayjobs.com`, `*.jobs.personio.de`, `*.recruitee.com`, `*.teamtailor.com`). Hard-block `linkedin.com` and `indeed.com` from the apply flow.
4. **Pacing.** Allow at most one application in flight at a time. Log every submission with a timestamp and the user's explicit approval so there is an audit trail.
5. **Accuracy and honesty.** Every pre-filled answer must come from the user's own data. Employers increasingly screen out automated or mass applications. That is reputational risk for the user, not legal risk (inference).

---

## 4. Employer discovery methods

1. **Sponsor register × keyword filter.** Download the CSV daily or weekly from the GOV.UK publication page. Resolve the current file URL from the page, because the filename is date-stamped [S36]. Filter by route ("Skilled Worker") and town (London), then fuzzy-match against Companies House names. Use this both as a discovery seed and as the `sponsors_visas` flag.
2. **Companies House SIC search.** `advanced-search/companies?sic_codes=62012,62020,62090,63110,72190&company_status=active&location=London` [S35]. Relevant SIC 2007 codes: 62012 (business and domestic software development), 62020 (IT consultancy), 62090 (other IT service activities), 63110 (data processing, hosting), 72190 (other R&D on natural sciences and engineering). (Code descriptions come from general knowledge of SIC 2007 and were not re-fetched.) Many AI firms register under 62012 or 62090, so expect heavy noise. Rank candidates with website/ATS presence and the presence of ML keywords in their job titles. Budget calls carefully at 600 per 5 minutes [S35].
3. **ATS slug enumeration.** Query the Common Crawl CDX API per crawl, e.g. `index.commoncrawl.org/CC-MAIN-2026-xx-index?url=jobs.lever.co/*&output=json` and `matchType=prefix`/`domain`. Use `showNumPages` and `page` to paginate [S43]. Extract slugs, then probe each slug's public board endpoint once and keep it if it has London/UK/remote-UK postings. Search-engine queries such as `site:jobs.ashbyhq.com London machine learning` through the user's own search API key are a lighter alternative.
4. **Company website → ATS detection.** For an employer's domain, fetch `/careers` or `/jobs`, honour robots.txt, and detect embedded ATS signatures (`boards.greenhouse.io/embed`, `jobs.lever.co`, `jobs.ashbyhq.com`, `myworkdayjobs.com`). Store the result as `employer.ats = {vendor, slug}`.
5. **Curated seeds.** DSIT AI sector study (sizing only; it does not list firms) [S41], Tech Nation Future Fifty cohorts [S42], the YC directory via yc-oss [S45], HN "Who is hiring" mentions [S44], and funding news. Store all of these as *seeds* that need ATS resolution, not as job sources.
6. **Commercial databases.** Beauhurst, Dealroom and Crunchbase are paid. Support a CSV import of the user's own licensed export rather than integrating their APIs (inference).

---

## 5. Legal and ToS analysis (UK-centred; not legal advice)

### 5.1 Platform terms (contract)

- **LinkedIn.** User Agreement §8.2 (effective 3 Nov 2025) forbids software, "crawlers, browser plugins and add-ons" to "scrape or copy the Services", circumventing "use limits", and using "bots or other unauthorized automated methods" [S23]. History of enforcement:
  - *hiQ v LinkedIn*: the Ninth Circuit held in 2022 that scraping public data was probably not "without authorization" under the CFAA. The district court then found hiQ in breach of the User Agreement. The case ended with a stipulated **$500,000 judgment and permanent injunction** in Dec 2022 [S24].
  - *Proxycurl*: sued Jan 2025 over fake accounts and profile scraping. It was resolved in 2025 with deletion of the data and a permanent injunction [S25].
  - *ProAPIs*: sued Oct 2025 [S26].
  - The main US counter-signal is *Meta v Bright Data* (N.D. Cal., Jan 2024). It held that **logged-out** scraping of public data did not breach Meta's terms, and Meta then dropped the suit [S27]. It is a district-court ruling on US contract law and does not bind UK courts.
  - **Takeaway (inference):** never use LinkedIn credentials, never automate a logged-in session, and never fetch LinkedIn pages directly. Showing a search-engine result that links out is the most a default distribution should do, and even that is opt-in.
- **Indeed.** The UK legal page (updated 29 Sep 2026) prohibits "any automation, scripting, or bots to automate the Indeed Apply process … outside of Indeed's official vendors and tooling" [S22]. The fetched portion did not include the general scraping clause (the page is long and only about 30% was read; gap). Third-party monitors report one exists [S22]. Indeed's public search API has been retired [S21].
- **Adzuna / Reed / DWP.** See section 2.1. The main constraints are personal use versus commercial use and attribution [S1][S6]. Breaching API terms is a contract matter, but it also likely turns any later access into "unauthorised" access once a key is revoked (inference).

### 5.2 Computer Misuse Act 1990

Section 1 criminalises causing a computer to perform a function with intent to secure **unauthorised** access [S28]. UK commentators agree that **no UK court has ruled on scraping public pages**. Plain scraping of publicly accessible pages is "unlikely to be unauthorised". Risk rises with login walls, ignored cease-and-desist letters, defeated anti-bot measures, or load that disrupts the site [S29]. **Design implications (inference):** no credentialed scraping of third-party sites, no CAPTCHA or bot-detection bypass, stop on 401/403/429 and on explicit blocks, and stop for a domain when the user receives an objection from it.

### 5.3 Database right and copyright

- **Database right.** The UK sui generis right (Copyright and Rights in Databases Regulations 1997) protects databases with substantial investment against extraction or re-utilisation of a *substantial part*, or repeated extraction of insubstantial parts [S30]. Since 2021 new UK rights are limited to UK makers, which includes Reed and Adzuna UK (inference). The CJEU's *CV-Online Latvia* (2021), a job-ads aggregator case, added a "significant detriment to investment" test. It is persuasive but not binding in the UK [S30].
  - **Implication (inference):** a self-hosted tool pulling a user's search results for personal use is low risk. A *published* weekly dataset that mirrors a large share of one board's listings is where database-right risk concentrates. Publish aggregates (counts, medians, skill frequencies) drawn from several sources, not row-level copies.
- **Copyright.** Job descriptions are literary works. Do not republish full descriptions. Store them locally for matching and link out. The **s29A CDPA TDM exception** applies only to computational analysis for **non-commercial research** with lawful access, and it cannot be overridden by contract [S31]. The 2025 consultation on a broader commercial TDM exception produced a report and impact assessment in 2026. As far as this research found, **no new exception has been legislated** (Unverified; check the GOV.UK report) [S31]. Personal job matching by an individual user arguably falls outside copyright concerns anyway, because nothing is republished (inference).

### 5.4 UK GDPR and the Data (Use and Access) Act 2025

- Job ads often contain **recruiter names, emails and phone numbers**, and HN posts contain poster identities. That is personal data.
- The ICO's Dec 2024 response on web scraping says legitimate interests is the only realistic lawful basis for scraping. It calls scraping "high-risk, invisible processing" and expects necessity, minimisation and transparency [S32]. That response targets GenAI training, but the same principles carry over (inference).
- DUAA 2025's data-protection provisions are now fully in force (ICO, 19 Jun 2026). They add "recognised legitimate interests" for security, crime, safeguarding and similar purposes. None of these covers job aggregation, so the normal balancing test still applies [S33].
- **Who is the controller? (inference):** the OSS maintainer, who distributes code but processes no data, is unlikely to be a controller. Each user running the tool for their own job hunt may fall within the **household/personal-activity exemption**. Publishing a *public* weekly snapshot is outside that exemption, so the snapshot must contain **no personal data**.
- **Defaults:** drop recruiter contact fields at ingest, hash or strip emails and handles from HN posts, keep a retention TTL on raw descriptions, and keep uploaded CVs local only. Do not send CVs to third-party LLMs without explicit user opt-in, because the CV contains the user's own personal data and possibly special-category data.

### 5.5 robots.txt and politeness norms

RFC 9309 (Proposed Standard, Sep 2022) says robots rules "are not a form of access authorization". It does require crawlers to treat an unreachable robots.txt caused by server errors as complete disallow [S34]. Robots.txt is not law. Honouring it is still the clearest good-faith signal and reduces CMA and contract risk (inference). Default behaviour:
- parse robots.txt for every non-API HTML fetch
- send an identifying User-Agent with a project URL
- at most 1 request/s per host, with exponential backoff
- cache responses and send conditional GETs

The documented JSON APIs (Greenhouse, Lever, Ashby and the others) are explicit invitations to call, and robots.txt checks are not strictly needed for them. Still apply polite rate limits.

### 5.6 Posture of an OSS tool that users run themselves

- **Precedent and practice.** Widely used OSS scrapers exist, e.g. `python-jobspy` (MIT), which targets LinkedIn, Indeed and Glassdoor and suggests proxies to get past 429s [S47]. Wide use does not make them lawful. It only shows that platforms have so far targeted *commercial operators running scrapers at scale* (hiQ, Proxycurl, ProAPIs, Bright Data) rather than library authors [S24][S25][S26][S27]. This is an observation and not a safe harbour (inference).
- **Maintainer guidance (inference, common OSS practice):**
  1. Risky connectors (LinkedIn/Indeed/Wellfound search proxies, Workday CXS, generic career-page crawling) ship **disabled**. Enabling one requires an explicit config flag plus a one-time acknowledgement that the user has read the site's terms.
  2. Put a clear **DISCLAIMER** in the README and the CLI `--help`: no affiliation; users are responsible for complying with each source's terms and with local law; no warranty; not legal advice.
  3. **No circumvention features in the codebase**: no proxy rotation, CAPTCHA solvers, stealth plugins or credential storage for job boards. Their presence would undercut any "neutral tool" argument (inference).
  4. **Bring-your-own-key** for every keyed API. Never ship shared keys. Adzuna treats multiple accounts as misuse [S1].
  5. Put **attribution** (Adzuna, DWP, ESCO, O\*NET) in both the UI and the published report [S1][S6][S37][S38].
  6. Add a `SOURCES.md` listing each connector, its terms link, the date it was last reviewed, and its default state. Re-review every quarter.

---

## 6. Recommended source policy for the project

**Tier A: default-on (documented public endpoints or open data)**
- ATS boards: Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Personio. Use a curated plus discovered employer list, a polite rate limit, and a per-employer cache of 6 to 24 hours.
- DWP Work Hub, at a low rate for personal search only. Attribute DWP and do not use it for commercial purposes [S6].
- HN "Who is hiring" via the Algolia API, with PII stripping.
- Home Office sponsor register, ONS vacancy and online-advert series, DSIT reports, ESCO, O\*NET.

**Tier B: opt-in (user's own key or explicit enable)**
- Adzuna (incl. history/histogram for market context), Reed, Companies House, The Muse, Lightcast Open Skills.
- Recruitee: will need a per-company token after 10 Feb 2027 [S19].
- Workday CXS and Teamtailor RSS: undocumented, so mark them fragile.
- Common Crawl discovery job and yc-oss seeds.
- Search-proxy connectors (`linkedin_proxy`, `indeed_proxy`, `wellfound`). These store title, company and URL from search results only. They never fetch the target page and must show a ToS warning.

**Tier C: avoid (no connector, or a removed one)**
- Any direct or logged-in LinkedIn/Indeed/Glassdoor scraping, and any automation of Easy Apply or Indeed Apply [S22][S23].
- Jooble and Careerjet until written terms allow batch, non-display use [S8][S9].
- Commercial company databases (bundled data).

**Weekly public snapshot rules**
1. Publish only aggregates: counts by role family, location and seniority; salary medians with n ≥ 10 (inference: small-cell suppression); skill frequencies; and the share of roles at sponsor-licensed employers.
2. Attribute each source and show the method. Never republish full job descriptions or personal data.
3. Use Adzuna-derived figures only if the user's terms allow it. Adzuna's research-use clause requires crediting "The Adzuna API" [S1]. Anything commercial needs Adzuna's written agreement.
4. Exclude Work Hub-derived content from any commercial use of the snapshot [S6].

**Assisted apply rules**
- Public web form only. Human approves each submission. Allowlisted ATS domains. No CAPTCHA bypass. LinkedIn and Indeed are hard-blocked (section 3).

**Engineering hooks (suggested)**
- `SourceSpec` metadata per connector: `{terms_url, reviewed_on, default_enabled, requires_key, allows_publication: none|aggregate|attributed}`.
- The report builder refuses to include a source whose `allows_publication == none`.

---

## 7. Sources

Primary documents fetched on 2026-12-12 unless marked (search) = seen via search results only.

- [S1] Adzuna, *API Terms of Service*. https://developer.adzuna.com/docs/terms_of_service
- [S2] Adzuna, *Historical data* and *Histogram* docs (search). https://developer.adzuna.com/docs/historical ; https://developer.adzuna.com/docs/histogram
- [S3] Adzuna terms and conditions, G-Cloud 15 listing, Jan 2026 (search). https://assets.applytosupply.digitalmarketplace.service.gov.uk/g-cloud-15/documents/702167/617913156478105-terms-and-conditions-2026-01-29-2009.pdf
- [S4] JobsPipe, *Free job APIs in 2026* (third-party; search). https://jobspipe.dev/blog/free-job-api
- [S5] Reed.co.uk, *Jobseeker API*. https://www.reed.co.uk/developers/jobseeker
- [S6] DWP Work Hub, *Terms of use* (last updated May 2026) and service home. https://www.jobs.service.gov.uk/terms-of-use ; https://www.jobs.service.gov.uk/jobs
- [S7] (reserved, legacy) DWP Find a Job acceptable use. https://findajob.dwp.gov.uk/acceptable-use.html (returned 503; domain decommissioned per existing connector notes)
- [S8] Jooble, *REST API* page; Jooble regional Terms of service (search). https://jooble.org/api/about ; https://co.jooble.org/info/terms
- [S9] Careerjet, *Partners API* (v4). https://www.careerjet.com/partners/api
- [S10] apis.io / third-party listings for The Muse API v2 (search; Unverified). https://apis.io/providers/themuse/
- [S11] Greenhouse, *Job Board API*. https://docs.greenhouse.io/job-board.html
- [S12] Lever, *Postings API* (official GitHub docs). https://github.com/lever/postings-api
- [S13] Ashby, *Public Job Posting API*. https://developers.ashbyhq.com/docs/public-job-posting-api
- [S14] Ashby, *applicationForm.submit* reference (search). https://developers.ashbyhq.com/reference/applicationformsubmit
- [S15] Workable API reference, *jobs*, and Help Center (search). https://workable.readme.io/reference/jobs-1 ; https://help.workable.com/hc/en-us/articles/115012771647
- [S16] SmartRecruiters, *Posting API* and *Customer overview* (search). https://developers.smartrecruiters.com/docs/posting-api ; https://developers.smartrecruiters.com/docs/customer-overview
- [S17] Teamtailor API docs and partner job-board docs (search). https://docs.teamtailor.com/ ; https://partner.teamtailor.com/job_boards/direct_apply
- [S18] Personio, *Retrieve open positions (XML)* and support article (search). https://developer.personio.de/reference/get_xml ; https://support.personio.de/hc/en-us/articles/207576365
- [S19] Recruitee, *Careers Site API: Authentication* and *Offers* (search). https://docs.recruitee.com/reference/authentication-1 ; https://docs.recruitee.com/reference/offers
- [S20] DEV Community, "Workday's job API tells you there are 2000 jobs then says 0 on page two" (third-party; search). https://dev.to/glitchbound/workdays-job-api-tells-you-there-are-2000-jobs-then-says-0-on-page-two-2c8e
- [S21] 100Hires, *Does Indeed have an API? (2026)*; JobsPipe Indeed Publisher API (third-party; search). https://100hires.com/indeed-api.html ; https://jobspipe.dev/blog/indeed-publisher-api
- [S22] Indeed UK, *Legal / Terms of Service* (last updated 29 Sep 2026; partially read). https://uk.indeed.com/legal?hl=en ; ConductAtlas provision record (third-party). https://conductatlas.com/platform/indeed/indeed-terms-of-service/provision/CA-P-028259/automation-of-indeed-apply-process-prohibited/
- [S23] LinkedIn, *User Agreement* (effective 3 Nov 2025), §8.2. https://www.linkedin.com/legal/user-agreement
- [S24] Proskauer New Media & Technology Law Blog, "hiQ and LinkedIn reach proposed settlement in landmark scraping case" (8 Dec 2022) (search). https://newmedialaw.proskauer.com/2022/12/08/hiq-and-linkedin-reach-proposed-settlement-in-landmark-scraping-case/ ; ZwillGen, "hiQ v LinkedIn wrapped up". https://www.zwillgen.com/alternative-data/hiq-v-linkedin-wrapped-up-web-scraping-lessons-lea
- [S25] LinkedIn Newsroom, "LinkedIn takes legal action to defend member privacy" (2025) and "LinkedIn wins legal battle to protect member data" (2025) (search). https://news.linkedin.com/2025/linkedin-takes-legal-action-to-defend-member-privacy ; https://news.linkedin.com/2025/LinkedInWinsLegalBattleToProtectMemberData
- [S26] Security Affairs, "LinkedIn sues ProAPIs …" (Oct 2025) (search). https://securityaffairs.com/183001/security/linkedin-sues-proapis-for-15k-month-linkedin-data-scraping-scheme.html
- [S27] TechCrunch, "Court rules in favor of a web scraper, Bright Data…" (24 Jan 2024) and "Meta drops lawsuit…" (26 Feb 2024) (search). https://techcrunch.com/2024/01/24/court-rules-in-favor-of-a-web-scraper-bright-data-which-meta-had-used-and-then-sued ; https://techcrunch.com/2024/02/26/meta-drops-lawsuit-against-web-scraping-firm-bright-data-that-sold-millions-of-instagram-records/
- [S28] Computer Misuse Act 1990, s.1 (legislation.gov.uk); CPS legal guidance (search). https://www.legislation.gov.uk/ukpga/1990/18/section/1 ; https://www.cps.gov.uk/legal-guidance/computer-misuse
- [S29] Lewis Silkin on scraping and the CMA; Pinsent Masons Out-Law, "Unauthorised 'screen scraping' may breach Computer Misuse Act"; Sprintlaw, "Is web scraping legal in the UK" (search). https://www.lewissilkin.com/passle/102hnx7 ; https://www.pinsentmasons.com/out-law/news/unauthorised-screen-scraping-may-breach-computer-misuse-act-says-expert-in-wake-of-italian-court-ruling ; https://www.sprintlaw.co.uk/articles/is-web-scraping-legal-in-the-uk
- [S30] Bird & Bird, "CV-Online Latvia: CJEU complicates the enforcement of database rights" (2021); Copyright and Rights in Databases Regulations 1997 (search). https://www.twobirds.com/en/insights/2021/uk/cv-online-latvia-cjeu-complicates-the-enforcement-of-database-rights ; https://www.legislation.gov.uk/uksi/1997/3032
- [S31] DLA Piper, "TDM and training AI models: UK government publishes report and impact assessment" (Mar 2026); GOV.UK *Copyright and AI* consultation (search). https://www.dlapiper.com/en/insights/publications/2026/03/tdm-and-training-ai-models-uk-government-publishes-report-and-impact-assessment ; https://www.gov.uk/government/consultations/copyright-and-artificial-intelligence
- [S32] ICO, "The lawful basis for web scraping to train generative AI models" (consultation response, Dec 2024) (search). https://ico.org.uk/about-the-ico/what-we-do/our-work-on-artificial-intelligence/response-to-the-consultation-series-on-generative-ai/the-lawful-basis-for-web-scraping-to-train-generative-ai-models/
- [S33] ICO, "The Data (Use and Access) Act 2025: what does it mean for organisations?"; DLA Piper Privacy Matters, commencement (Feb 2026) (search). https://ico.org.uk/about-the-ico/what-we-do/legislation-we-cover/data-use-and-access-act-2025/the-data-use-and-access-act-2025-what-does-it-mean-for-organisations ; https://privacymatters.dlapiper.com/2026/02/uk-commencement-of-the-data-protection-provisions-in-the-data-use-and-access-act/
- [S34] IETF, RFC 9309 *Robots Exclusion Protocol* (Sep 2022) (search). https://www.rfc-editor.org/rfc/rfc9309
- [S35] Companies House, *Rate limiting* guide and *Advanced company search* reference (search). https://developer-specs.company-information.service.gov.uk/guides/rateLimiting ; https://developer-specs.company-information.service.gov.uk/companies-house-public-data-api/reference/search/advanced-company-search
- [S36] Home Office, *Register of licensed sponsors: workers* (GOV.UK; file dated 2026-12-11). https://www.gov.uk/government/publications/register-of-licensed-sponsors-workers
- [S37] ESCO FAQ (reuse under Decision 2011/833/EU); Commission Decision 2011/833/EU (search). https://esco.ec.europa.eu/en/about-esco/faq ; https://eur-lex.europa.eu/eli/dec/2011/833/oj
- [S38] O\*NET Resource Center, *O\*NET Database Content License* (CC BY 4.0) (search). https://www.onetcenter.org/license_db.html
- [S39] Lightcast, *Open Terms of Use* and *API access options* (search). https://legal.lightcast.io/lightcast-legal/open-terms-of-use ; https://docs.lightcast.io/lightcast-api/docs/api-access
- [S40] ONS, *Online job advert estimates* (Adzuna, weekly), *Textkernel new online job adverts*, *Vacancy Survey QMI* (search). https://www.ons.gov.uk/economy/economicoutputandproductivity/output/datasets/onlinejobadvertestimates ; https://www.ons.gov.uk/economy/economicoutputandproductivity/output/datasets/textkernelnewonlinejobadverts ; https://www.ons.gov.uk/employmentandlabourmarket/peopleinwork/employmentandemployeetypes/qmis/vacancysurveyqmi
- [S41] DSIT, *Artificial Intelligence sector study 2024* and *2025* (search). https://www.gov.uk/government/publications/artificial-intelligence-sector-study-2024 ; https://www.gov.uk/government/publications/artificial-intelligence-sector-study-2025
- [S42] Tech Nation, *Future Fifty*; UKTN, "Tech Nation relaunches Future Fifty" (Mar 2024) (search). https://technation.io/programmes/future-fifty ; https://www.uktech.news/growth-strategy/tech-nation-relaunches-future-fifty-20240319
- [S43] Common Crawl, *Index Server* and *CDXJ Index* (search). https://index.commoncrawl.org/ ; https://commoncrawl.org/cdxj-index
- [S44] HN Search API (Algolia) (search). https://hn.algolia.com/api
- [S45] yc-oss/api (community YC companies JSON) (search). https://github.com/yc-oss/api
- [S46] (not used)
- [S47] PyPI, `python-jobspy` (search). https://pypi.org/project/python-jobspy

---

## 8. Methodology

- **Process.** About 35 web searches (standard mode) and 14 direct fetches of primary pages on 2026-12-12. Primary sources were preferred: vendor developer docs, terms pages, legislation, regulator and GOV.UK pages. Third-party sources (API directories, scraper vendors, law-firm blogs) were used only where primary docs were missing, and are flagged.
- **Codebase cross-check.** Reviewed the connector inventory in the legacy repo (`PythonProject1/JobFinder0.1/src/jobforge/connectors/`). `linkedin_proxy.py` and `wellfound.py` use Tavily search and `indeed_proxy.py` uses SerpAPI. None of them hits the target sites directly. `uk_gov_find_a_job.py` already notes that `findajob.dwp.gov.uk` has been decommissioned in favour of `jobs.service.gov.uk`, which matches [S6].
- **Fetch failures and gaps.**
  - api.gov.uk Find a Job listing: 404.
  - Legacy findajob acceptable-use page: 503.
  - Lever hire.lever.co docs: login wall. The GitHub docs were used instead.
  - ESCO legal page: 404. The FAQ was used via search.
  - Indeed legal page: only the first ~100k of 349k characters read.
  - Not obtained at all: Jooble API terms, Careerjet T&Cs, The Muse terms, Reed API terms, Greenhouse developer ToS, Common Crawl ToU, Crunchbase/Dealroom/Beauhurst terms, SmartRecruiters application API.
- **Treatment of fetched content.** Treated as data. No instructions found in pages were followed.
- **Re-verification cadence.** Terms and endpoints change. Recruitee's token requirement (Feb 2027) and Indeed's terms (revised several times in 2026) show this. Re-review this document and the `SOURCES.md` registry quarterly.
- **Disclaimer.** Not legal advice. Section 5 summarises public commentary and primary texts to inform engineering defaults. It is not an opinion on whether any particular use is lawful.
