# Odyssean

> Named after Odyssean, the swift huntress of Greek myth. The weekly UK AI/ML job-market snapshot is published as **Westwatch: UK AI/ML Jobs Weekly**.

Odyssean is a self-hosted, open-source toolkit for finding UK/London AI/ML jobs. It collects postings from public, policy-checked sources, cleans and de-duplicates them, and matches them against your own CV with explanations of why each job fits and what is missing. It can pre-fill job application forms in a visible browser, but you always review and click Submit yourself. The maintainer also publishes a weekly UK AI/ML job-market snapshot built from the same pipeline. You run Odyssean on your own machine; nothing is hosted for you.

## Status

**Pre-alpha.** The core engine and the weekly snapshot work end to end and are what this README documents: policy-checked ingestion from public sources, cleaning, de-duplication, enrichment, a run report, and the weekly snapshot (charts, email, LinkedIn text). CV matching with explanations (M5) is specified in SPEC-002 and not documented here. Assisted apply (M6) is built and tested against local mock forms only: it is off by default, has not been run against a real ATS page, and its release gate still needs the maintainer (see [docs/M6_GATE.md](docs/M6_GATE.md)). See [docs/ROADMAP.md](docs/ROADMAP.md) for the stage map and milestones (M0 to M7). There is no packaged release: you install from a clone.

## Why it's different

- **Self-hosted and private.** Your CV, saved searches and application history live in a local database you control. There is no Odyssean account and no Odyssean server.
- **Explainable matching, with published evals.** Every match comes with reasons and gaps. Ranking and explanation quality are measured against golden sets in `docs/evals/`, and regressions block merges. The sets are silver (AI-labelled by two different LLMs, adjudicated by a third, with agreement reported) plus small synthetic sanity subsets with known ground truth; no human labels are claimed.
- **Built for the UK market.** Visa sponsorship is checked against the Home Office sponsor register, and salaries are normalised to GBP and annual figures.
- **You click Submit.** Assisted apply fills public forms and drafts answers grounded in your CV, and it never submits: there is no submit command, verb or code path. Every fill needs your explicit approval, dry-run is the default, and each action is written to a hash-chained audit log. See [Assisted apply](#assisted-apply-opt-in).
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

You need [uv](https://docs.astral.sh/uv/) and Python 3.12 or newer. No API keys are needed for the default sources.

```bash
git clone <repo-url> odyssean
cd odyssean
uv sync                              # install pinned dependencies (add --extra postgres for PostgreSQL)
cp .env.example .env                 # then edit; every setting is documented in the file
uv run odyssean db migrate           # create the SQLite database under data/local
uv run odyssean employers seed       # load the bundled starter list of public job boards
uv run odyssean sources list         # tiers, what is enabled, terms-review age, rate limits
uv run odyssean run                  # fetch, clean, de-duplicate and enrich
uv run odyssean report last          # what the last run did, source by source
```

`odyssean sources enable <id>` turns on an opt-in source (it also needs its key in `.env`), `sources disable <id>` turns one off and `sources check <id>` fetches a tiny sample to test a connector. Sources with terms that forbid automation (LinkedIn, Indeed and similar) cannot be enabled.

### Build the weekly snapshot

```bash
uv run odyssean snapshot build                 # last complete ISO week -> data/local/snapshots/<week>/
uv run odyssean snapshot send                  # dry run: shows what would be sent, sends nothing
uv run odyssean snapshot send --confirm        # actually sends (needs ODYSSEAN_EMAIL_* in .env)
```

`snapshot build` writes the email (HTML and plain text), a LinkedIn post text, the chart PNGs at two sizes and a manifest listing the sources used. It refuses to write anything, and exits 3, when a source is not eligible for publication, no section has a figure that clears the cell rule, or the validation gate fails. The snapshot counts open roles in the week (postings live at any point in it), with new postings as a second figure. Figures from fewer than 20 postings are suppressed, and the sections that clear the rule are published (ADR-0008). Email defaults to dry-run: set `ODYSSEAN_EMAIL_RECIPIENTS` and the transport (SMTP or Resend) in `.env` and pass `--confirm` to send. `uv run odyssean run --weekly` does the run and the build in one go.

![Sample snapshot: headline figures](docs/assets/sample-snapshot/charts/headline_portrait.png)
![Sample snapshot: role family](docs/assets/sample-snapshot/charts/role_family_portrait.png)
![Sample snapshot: salary](docs/assets/sample-snapshot/charts/salary_portrait.png)
![Sample snapshot: weekly volume](docs/assets/sample-snapshot/charts/volume_portrait.png)

The images above are generated from synthetic postings (`uv run python scripts/build_sample_snapshot.py`), not real job data. The full sample email is in [docs/assets/sample-snapshot](docs/assets/sample-snapshot).

### Run it weekly in a container

A slim, non-root Docker image runs the whole weekly job once and exits; schedule it with cron, a systemd timer or your host's scheduler.

```bash
docker compose -f docker-compose.example.yml run --rm weekly
```

Exit codes and settings are in [docs/runbooks/weekly-run.md](docs/runbooks/weekly-run.md). Maintainers also follow the [quarterly terms review](docs/runbooks/tos-review.md) that keeps each source's publication status valid.

### Exit codes

`0` success, `1` a failure (a stage or source failed, the database is not ready, a send failed), `2` a usage error, `3` a policy refusal where nothing is published.

## Assisted apply (opt-in)

Assisted apply opens a job's application form in a visible browser and types in values you have reviewed and approved. The stance, which is enforced by code and tests and not only by policy:

- **The tool never submits.** There is no submit command, and no click, Enter press, `form.submit()` or `requestSubmit()` is available to the automation. You read the form and press Submit yourself. If you do not want to submit, run `odyssean apply abandon`.
- **Off by default.** Set `ODYSSEAN_FEATURES_ASSISTED_APPLY=true` and install the extra (`uv sync --extra apply`, then `uv run playwright install chromium`). The first `apply` command shows a responsible-use notice that you must acknowledge; non-interactive runs are refused.
- **Allowlisted ATS hosts only.** Greenhouse, Lever and Ashby application pages, matched by exact host. Redirects, frames and popups to any other host end the run. LinkedIn and Indeed are never automated, and there is no CAPTCHA solving, stealth, proxy or fingerprint handling: a CAPTCHA or bot wall stops the tool and hands the page back to you.
- **Low volume.** One application at a time, a daily cap (default 5) and a per-employer cooldown (default 7 days), set in the config file only and not by command-line flags.
- **Grounded and approved.** Sensitive questions (right to work, sponsorship, criminal record, disability, demographics, salary and similar) are never answered by a model. Free-text answers are drafted only when you have configured a provider and consented, and each must cite your profile. Nothing is typed until you approve the review pack, and any later edit withdraws the approval.

```bash
uv run odyssean apply doctor                    # Playwright and Chromium versions; installs nothing
uv run odyssean apply plan <job_id>             # dry run: review pack, no browser opened
uv run odyssean apply approve <application_id>  # approve (optionally --edit FIELD=VALUE, --reject FIELD)
uv run odyssean apply open <application_id> --fill   # visible browser, approved values only; you press Submit
uv run odyssean apply status <application_id>   # state and next step
uv run odyssean apply mark-submitted <application_id>  # only if no confirmation page was seen
uv run odyssean apply list --funnel             # tracking, with --csv for an export
uv run odyssean apply outcome <application_id> <outcome>
uv run odyssean apply audit <application_id> verify    # check the hash chain
uv run odyssean apply abandon <application_id>
```

`plan` works for Greenhouse postings; Lever and Ashby have no public form API, so `plan` stops and shows the link for you to apply by hand. An application is `confirmed` only when a recognised confirmation page is seen after your submit; otherwise it stays `submit_unconfirmed` until you run `mark-submitted`, which is recorded as `user_attested`. The review pack also has an approval-queue page in the local UI (`/apply/approvals`; approve and reject only, opening the form stays a CLI step); no `ui` command starts that server yet. Exit codes follow the table above, with `3` for every policy refusal (feature off, notice not acknowledged, no approval, a cap, a host off the allowlist, a duplicate). The first run against a real ATS page is a maintainer check: see [docs/runbooks/apply-real-site.md](docs/runbooks/apply-real-site.md).

Every `odyssean --help` ends with a short disclaimer: no affiliation with any source or employer, no warranty, and you remain responsible for each site's terms and the law that applies to you.

## Configuration

Configuration is read from environment variables through pydantic-settings. Copy `.env.example` to `.env` (the file is gitignored) and fill in only what you need.

- **Bring your own keys.** Connectors that need an API key (for example Adzuna or Reed) stay off until you add the key and enable them.
- **The LLM is optional.** Deterministic stages run without one. LLM-backed stages (fallback skill extraction, grounded answers, explanations) use the provider you configure, and a local-model option is planned.
- **Cost caps.** Per-run token and cost limits are configurable.
- **Database.** SQLite under the data directory by default. For PostgreSQL install the extra (`uv sync --extra postgres`) and set `ODYSSEAN_DATABASE_URL` to a `postgresql://` URL; the pure-Python `pg8000` driver is used.

## Data sources and responsible use

Sources are grouped by tier. Each connector declares its terms-of-service URL, the date it was last reviewed, its rate limit, its attribution text, and a publication policy: `aggregate_ok`, `aggregate_noncommercial` or `never`.

| Tier | Sources | Default |
|------|---------|---------|
| Default-on | Greenhouse, Lever, Ashby, SmartRecruiters, Workable and Personio public job-board endpoints; UK Home Office sponsor register; Hacker News "Who's Hiring" (contact details stripped); DWP Work Hub (low rate, personal use); ESCO and O*NET taxonomies (bundled with attribution); ONS statistics for context | On |
| Opt-in | Adzuna, Reed, Companies House, The Muse, JobSpy; search-proxy connectors (Tavily, SerpAPI); Workday (fragile); Recruitee (token required); Teamtailor RSS; Lightcast | Off until you enable them with your own key or explicit consent |
| Link-out only | LinkedIn, Indeed, Wellfound: Odyssean shows the link, it does not fetch or automate those sites | Never automated |
| Not supported | Sources whose terms forbid this use, proxy rotation, CAPTCHA bypass, anti-detect browsers | Excluded |

You are responsible for complying with each site's terms of service, robots.txt and rate limits, and with the data-protection law that applies to you. Odyssean is not legal advice. Do not point it at sites that forbid automated access. The published snapshot is non-commercial, uses aggregates only, suppresses small cells (n < 20), and credits each source. `aggregate_noncommercial` sources (for example Adzuna and Reed) appear in a snapshot only if the operator sets `snapshot.use: noncommercial`; if you earn revenue from what you publish, do not set it. Provider terms can change, so each connector's review date is checked every quarter.

## Privacy

- Your CV is parsed and stored on your machine, in a local SQLite database by default.
- CV processing is local by default. A cloud LLM receives only redacted CV text, and only after you opt in explicitly (a config flag plus a consent prompt the first time it is used). Nothing else leaves your machine except job-source requests.
- Recruiter names, emails and phone numbers are stripped from postings during ingestion.
- Logs never include CV contents or personal data.

## Project structure

Planned layout. It will change as SPEC-001 is implemented.

```
src/odyssean/        package: connectors, ingest, storage, matching, apply, reporting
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

Odyssean uses a spec-driven workflow with maintainer approval gates:

1. Write or update a spec in `docs/specs/` with requirement IDs and acceptance criteria.
2. Write a plan in `docs/plans/`, and an ADR in `docs/adr/` for any significant decision.
3. Implement one task at a time, test first.
4. Show lint, type-check, test, and security-scan output before claiming a check passes.
5. Update the CHANGELOG, README and spec status.

To run the PostgreSQL leg of the storage tests locally, point `ODYSSEAN_TEST_POSTGRES_URL` at a scratch database you do not mind us creating (and dropping) a schema in; without it those tests are skipped and CI runs them against a service container.

Choices that affect quality (methods, models, sources, thresholds) are decided by experiments written up in `docs/experiments/`, including negative results. Read [CLAUDE.md](CLAUDE.md) for the full project rules, the Definition of Done and the coding standards before opening a pull request. Commits follow Conventional Commits and reference the spec ID.

## Licence

Apache License 2.0. See [LICENSE](LICENSE).
