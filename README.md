# Atalanta

> Named after Atalanta, the swift huntress of Greek myth. The weekly UK AI/ML job-market snapshot is published as **The Ravenry**.

Atalanta is a self-hosted, open-source toolkit for finding UK/London AI/ML jobs. It collects postings from public, policy-checked sources, cleans and de-duplicates them, and matches them against your own CV with explanations of why each job fits and what is missing. It can pre-fill job application forms in a visible browser, but you always review and click Submit yourself. The maintainer also publishes a weekly UK AI/ML job-market snapshot built from the same pipeline. You run Atalanta on your own machine; nothing is hosted for you.

## Status

**Pre-alpha, under active design.** No installable release exists yet. Interfaces, schemas and the stack are still being decided through specs, plans and experiments. See [docs/ROADMAP.md](docs/ROADMAP.md) for the stage map and milestones (M0 to M7).

## Why it's different

- **Self-hosted and private.** Your CV, saved searches and application history live in a local database you control. There is no Atalanta account and no Atalanta server.
- **Explainable matching, with published evals.** Every match comes with reasons and gaps. Ranking and explanation quality are measured against golden sets in `docs/evals/`, and regressions block merges. The sets are silver (AI-labelled by two different LLMs, adjudicated by a third, with agreement reported) plus small synthetic sanity subsets with known ground truth; no human labels are claimed.
- **Built for the UK market.** Visa sponsorship is checked against the Home Office sponsor register, and salaries are normalised to GBP and annual figures.
- **You click Submit.** Assisted apply fills public forms and drafts answers grounded in your CV. Every submission needs your explicit approval. Dry-run is the default, and each action is written to an audit log.
- **ATS-first, legal sourcing.** Prefers public job-board endpoints (Greenhouse, Lever, Ashby and similar) and official data. Connectors that carry terms-of-service risk ship disabled. LinkedIn and Indeed are never scraped or automated.

## Architecture

The pipeline runs as twelve stages. Each stage has an owner metric, and a baseline is measured before changes are made.

```mermaid
flowchart LR
    S1[1. Discover] --> S2[2. Acquire]
    S2 --> S3[3. Normalise]
    S3 --> S4[4. Dedup / entity resolution]
    S4 --> S5[5. Enrich]
    S5 --> S6[6. Store and index]
    S6 --> S8[8. Match and rank]
    S7[7. CV parse] --> S8
    S8 --> S9[9. Explain and gaps]
    S9 --> S10[10. Assisted apply]
    S10 --> S11[11. Track]
    S6 --> S12[12. Market intelligence]
    S12 --> Snap[(Weekly snapshot report)]
```

## Quick start

> Coming in M0. The commands below are placeholders and will not work yet.

```bash
git clone <repo-url> atalanta
cd atalanta
uv sync                      # install pinned dependencies
cp .env.example .env         # add the keys you want to use
uv run atalanta --help       # CLI defined in SPEC-001
uv run atalanta scout        # placeholder: first ingestion run
```

## Configuration

Configuration is read from environment variables through pydantic-settings. Copy `.env.example` to `.env` (the file is gitignored) and fill in only what you need.

- **Bring your own keys.** Connectors that need an API key (for example Adzuna or Reed) stay off until you add the key and enable them.
- **The LLM is optional.** Deterministic stages run without one. LLM-backed stages (fallback skill extraction, grounded answers, explanations) use the provider you configure, and a local-model option is planned.
- **Cost caps.** Per-run token and cost limits are configurable.
- **Database.** SQLite under the data directory by default. For PostgreSQL install the extra (`uv sync --extra postgres`) and set `ATALANTA_DATABASE_URL` to a `postgresql://` URL; the pure-Python `pg8000` driver is used.

## Data sources and responsible use

Sources are grouped by tier. Each connector declares its terms-of-service URL, the date it was last reviewed, its rate limit, its attribution text, and a publication policy: `aggregate_ok`, `aggregate_noncommercial` or `never`.

| Tier | Sources | Default |
|------|---------|---------|
| Default-on | Greenhouse, Lever, Ashby, SmartRecruiters, Workable and Personio public job-board endpoints; UK Home Office sponsor register; Hacker News "Who's Hiring" (contact details stripped); DWP Work Hub (low rate, personal use); ESCO and O*NET taxonomies (bundled with attribution); ONS statistics for context | On |
| Opt-in | Adzuna, Reed, Companies House, The Muse, JobSpy; search-proxy connectors (Tavily, SerpAPI); Workday (fragile); Recruitee (token required); Teamtailor RSS; Lightcast | Off until you enable them with your own key or explicit consent |
| Link-out only | LinkedIn, Indeed, Wellfound: Atalanta shows the link, it does not fetch or automate those sites | Never automated |
| Not supported | Sources whose terms forbid this use, proxy rotation, CAPTCHA bypass, anti-detect browsers | Excluded |

You are responsible for complying with each site's terms of service, robots.txt and rate limits, and with the data-protection law that applies to you. Atalanta is not legal advice. Do not point it at sites that forbid automated access. The published snapshot is non-commercial, uses aggregates only, suppresses small cells (n < 20), and credits each source. `aggregate_noncommercial` sources (for example Adzuna and Reed) appear in a snapshot only if the operator sets `snapshot.use: noncommercial`; if you earn revenue from what you publish, do not set it. Provider terms can change, so each connector's review date is checked every quarter.

## Privacy

- Your CV is parsed and stored on your machine, in a local SQLite database by default.
- CV processing is local by default. A cloud LLM receives only redacted CV text, and only after you opt in explicitly (a config flag plus a consent prompt the first time it is used). Nothing else leaves your machine except job-source requests.
- Recruiter names, emails and phone numbers are stripped from postings during ingestion.
- Logs never include CV contents or personal data.

## Project structure

Planned layout. It will change as SPEC-001 is implemented.

```
src/atalanta/        package: connectors, ingest, storage, matching, apply, reporting
tests/               unit, integration (recorded fixtures) and end-to-end tests
docs/
  ROADMAP.md         stage map and milestones
  specs/             SPEC-xxx: requirements with testable acceptance criteria
  plans/             PLAN-xxx: tasks, risks, test plan
  adr/               architecture decision records
  experiments/       EXP-xxx: reproducible method and threshold experiments
  evals/             golden evaluation sets and thresholds
  research/          R-01..R-04 landscape and method reports
scripts/             maintenance and snapshot jobs
```

## Contributing

Atalanta uses a spec-driven workflow with maintainer approval gates:

1. Write or update a spec in `docs/specs/` with requirement IDs and acceptance criteria.
2. Write a plan in `docs/plans/`, and an ADR in `docs/adr/` for any significant decision.
3. Implement one task at a time, test first.
4. Show lint, type-check, test, and security-scan output before claiming a check passes.
5. Update the CHANGELOG, README and spec status.

To run the PostgreSQL leg of the storage tests locally, point `ATALANTA_TEST_POSTGRES_URL` at a scratch database you do not mind us creating (and dropping) a schema in; without it those tests are skipped and CI runs them against a service container.

Choices that affect quality (methods, models, sources, thresholds) are decided by experiments written up in `docs/experiments/`, including negative results. Read [CLAUDE.md](CLAUDE.md) for the full project rules, the Definition of Done and the coding standards before opening a pull request. Commits follow Conventional Commits and reference the spec ID.

## Licence

Apache License 2.0. See [LICENSE](LICENSE).
