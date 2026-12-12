# Employer seed list

`employer_seed.csv` is a starter list of 47 employers with a **public** job board on one
of the six default-on ATS vendors, in the CSV format of `odyssean employers import`:
`name, ats_vendor, board_slug, companies_house_number, active`. Import it with
`odyssean employers seed`. It is a starting point, not a coverage claim: add your own employers
with `employers add` or `employers import`, and deactivate any you do not want.

## What it contains, and what it does not

- Company name and public board slug only. No people, no contact details, no Companies House
  numbers (left blank), nothing scraped from a personal page. Every row is `active`.
- Slugs are the public identifiers in each vendor's own board URL (for example
  `boards.greenhouse.io/<slug>`). No endpoint other than the public job-board API was used.
- The names are the maintainer's choice of UK and London AI/ML employers and large tech
  employers with London data and ML teams (the author's judgement, not a ranking and not an
  endorsement). Names and slugs are facts about public pages; the postings behind them belong to
  the employers.

## Provenance and verification

Candidate slugs (about 224) were guessed from company names by the maintainer's assistant.
Each was checked with **one** polite GET on **2026-12-12** to the vendor's public board API (an
identifying User-Agent, 1.5 seconds between requests, no retries, no proxies):

| Vendor | URL pattern requested |
|---|---|
| greenhouse | `https://boards-api.greenhouse.io/v1/boards/<slug>/jobs` |
| lever | `https://api.lever.co/v0/postings/<slug>?mode=json` |
| ashby | `https://api.ashbyhq.com/posting-api/job-board/<slug>` |
| workable | `https://apply.workable.com/api/v1/widget/accounts/<slug>` |
| smartrecruiters | `https://api.smartrecruiters.com/v1/companies/<slug>/postings?limit=100` |
| personio | `https://<slug>.jobs.personio.de/xml?language=en` |

A row was **kept** only if the answer was HTTP 200, listed at least one posting, and the body
mentioned London or the UK at least once (a rough count, shown below, not a posting count),
and the employer fits the list's purpose. Slugs that answered 404, answered 200 with no postings
(Workable and SmartRecruiters answer 200 for unknown accounts), or showed no UK mention were
dropped. Boards change: a slug that resolves today can 404 later, which the ATS connectors
handle by skipping that employer and marking the fetch incomplete.

| Board | Name | Postings at check | UK or London mentions |
|---|---|---|---|
| `ashby/baseten` | Baseten | 112 | 34 |
| `ashby/cognition` | Cognition | 147 | 98 |
| `ashby/cohere` | Cohere | 116 | 643 |
| `ashby/decagon` | Decagon | 88 | 219 |
| `ashby/deepgram` | Deepgram | 41 | 32 |
| `ashby/elevenlabs` | ElevenLabs | 84 | 153 |
| `ashby/faculty` | Faculty | 95 | 494 |
| `ashby/fireworks` | Fireworks AI | 103 | 68 |
| `ashby/granola` | Granola | 24 | 149 |
| `ashby/harvey` | Harvey | 337 | 140 |
| `ashby/helsing` | Helsing | 164 | 134 |
| `ashby/langchain` | LangChain | 105 | 277 |
| `ashby/legora` | Legora | 332 | 279 |
| `ashby/lovable` | Lovable | 79 | 270 |
| `ashby/mercor` | Mercor | 100 | 212 |
| `ashby/modal` | Modal Labs | 63 | 19 |
| `ashby/openai` | OpenAI | n/a (over 6 MB, read cut) | 150 |
| `ashby/perplexity` | Perplexity | 146 | 157 |
| `ashby/poolside` | Poolside | 4 | 19 |
| `ashby/replit` | Replit | 36 | 12 |
| `ashby/sierra` | Sierra | 201 | 161 |
| `ashby/snowflake` | Snowflake | 411 | 114 |
| `ashby/speechmatics` | Speechmatics | 8 | 9 |
| `ashby/synthesia` | Synthesia | 19 | 116 |
| `ashby/wayve` | Wayve | 143 | 582 |
| `ashby/writer` | Writer | 49 | 171 |
| `greenhouse/anthropic` | Anthropic | 718 | 112 |
| `greenhouse/canonical` | Canonical | 320 | 45 |
| `greenhouse/cloudflare` | Cloudflare | 551 | 216 |
| `greenhouse/databricks` | Databricks | 802 | 97 |
| `greenhouse/datadog` | Datadog | 405 | 44 |
| `greenhouse/deliveroo` | Deliveroo | 185 | 336 |
| `greenhouse/elastic` | Elastic | 347 | 46 |
| `greenhouse/gocardless` | GoCardless | 28 | 16 |
| `greenhouse/graphcore` | Graphcore | 131 | 117 |
| `greenhouse/isomorphiclabs` | Isomorphic Labs | 41 | 60 |
| `greenhouse/mongodb` | MongoDB | 450 | 12 |
| `greenhouse/monzo` | Monzo | 66 | 96 |
| `greenhouse/scaleai` | Scale AI | 162 | 36 |
| `greenhouse/stripe` | Stripe | 734 | 49 |
| `lever/palantir` | Palantir Technologies | n/a (over 6 MB, read cut) | 200 |
| `personio/personio` | Personio | 63 | 61 |
| `smartrecruiters/Canva` | Canva | 40 | 39 |
| `smartrecruiters/Experian` | Experian | 419 | 70 |
| `smartrecruiters/Wise` | Wise | 373 | 163 |
| `workable/huggingface` | Hugging Face | 7 | 0 |
| `workable/lyst` | Lyst | 7 | 43 |

One exception to the UK rule: `workable/huggingface` is kept with no UK mention in its 7
recorded postings because it is the only other Workable board that resolved with postings; the UK
filter downstream decides what is used.

Two rows (OpenAI on Ashby, Palantir on Lever) have more than 6 MB of postings, so the check read
only the first 6 MB; both answered 200 with many UK mentions.

### Dropped candidates

- ashby, HTTP 404 (13): anysphere, clay, cleo, cursor, glean, hume, lighton, luminance, sana, tessl, together, wandb, weights-and-biases
- ashby, no postings or unknown account (1): vercel
- ashby, resolved but not kept (no UK postings at the time, or not AI/ML-relevant) (11): anyscale, ashby, cerebras, character, linear, notion, pinecone, ramp, relevanceai, runway, supabase
- greenhouse, HTTP 404 (33): arm, benevolentai, bloomberg, causalens, checkoutcom, cleargrasp, cleoai, darktrace, deepl, exscientia, faculty, faculty-ai, gousto, improbable, kraken, lighton, luminance, ocadotechnology, octoenergy, onfido, oxa, oxfordnanopore, paddle, peakai, quantexa, signal-ai, skyscanner, starlingbank, synthesia, thoughtmachine, tractable, truelayer, wayve
- greenhouse, resolved but not kept (no UK postings at the time, or not AI/ML-relevant) (5): brainlabs, cleo, hellofresh, stabilityai, wise
- lever, HTTP 404 (25): blenheimchalcot, bumble, cleargrasp, cleo, cognism, form3, immersivelabs, kinnevik, luminance, mistral, multiverse, netcompany, nothing, octopus, oxa, paysend, peak, pleo, ravelin, stabilityai, sumup, thoughtmachine, tide, tractable, wise
- lever, no postings or unknown account (2): signal, spotify
- lever, resolved but not kept (no UK postings at the time, or not AI/ML-relevant) (2): moonpig, zopa
- personio, HTTP 404 (27): aleph-alpha, black-forest-labs, blinkist, celonis, cleo, cognigy, contentful, deepl, flix, forto, getyourguide, helsing, langdock, luminance, mambu, mindfoundry, moonfare, n26, parloa, peak, raisin, signal, staffbase, sumup, taxfix, trade-republic, wefox
- personio, no postings or unknown account (1): tado
- smartrecruiters, no postings or unknown account (20): AstraZeneca, BNPParibas, Cleo, DeepMind, Deloitte, Dyson, GSK, Intuit, Mistral, Ocado, Sage, Skechers, Sopra, Spotify, Square, Tractable, Ubisoft, Visa, Wayve, Zalando
- smartrecruiters, resolved but not kept (no UK postings at the time, or not AI/ML-relevant) (5): BoschGroup, LinkedIn3, McDonaldsCorporation, ServiceNow, SmartRecruiters
- workable, HTTP 404 (14): bloomsbury-ai, cambridgeconsultants, cmr-surgical, evolution-ai, faculty, graphcore, hazy, jukedeck, lightricks, mind-foundry, mindfoundry, tessian, tractable, ultraleap
- workable, no postings or unknown account (18): babylon, benevolentai, brainomix, cera, cleo, cognism, darktrace, five, five-ai, improbable, onfido, oxa, peak, prolific, quantexa, satalia, signal-ai, wayve

## Optional external seeds (off by default, nothing bundled)

`odyssean/seed/external.py` lists two outside sources as opt-in only. Nothing from either is in
this repository, and nothing is fetched unless the user selects one:

- `yc_oss`: community JSON mirror of the Y Combinator company directory
  (https://github.com/yc-oss/api). Unofficial mirror, not a YC product; no licence was verified
  here. Check the mirror's licence and YC's terms before using or redistributing it.
- `tech_nation_future_fifty`: Tech Nation Future Fifty cohort pages
  (https://technation.io/programmes/future-fifty). Programme web pages with no open-data licence
  found (R-03); manual use for your own search only.
