# Runbook: quarterly source terms review

Why: provider terms change, and the weekly snapshot may only use a source whose terms were
reviewed recently (SPEC-001 NFR-8, ADR-0002, THREAT_MODEL T-32). The build enforces it: a source
whose `tos_reviewed_on` is more than 92 days old is dropped from the snapshot, and forcing it with
`--sources` exits 3 and writes nothing.

Owner: the maintainer. Cadence: every quarter, and at once when a provider announces a change.
Allow about two hours.

## 1. See what is due

```bash
uv run odyssean sources list
```

The "ToS review" column is the age in days. Anything at 75 days or more is due this round; 92 days
or more is already blocked from the snapshot. A source that is blocked or `avoid` tier is reviewed
too, because a change may let it in.

## 2. Review each source

For every due source, open `tos_url` (declared in the connector file under
`src/odyssean/connectors/`, or in `connectors/catalogue.py` for link-out sources) and check:

1. Does the page still exist, and has its text changed since the last review (compare with the
   archived copy, see step 4)?
2. Is automated access still allowed, at our declared `rate_limit`? Check robots.txt too if
   `checks_robots_txt` is true.
3. May aggregate statistics be published? Is non-commercial use still the condition, and is our use
   still non-commercial (no revenue, sponsorship or paid distribution)? If not, set `publication`
   to `never` (see step 5).
4. Is the attribution wording still what the provider asks for? Update `attribution` if not.
5. Does the connector still behave: `uv run odyssean sources check <id>` (needs the network and any
   key). A failure here is a code issue, not a terms issue; raise an issue and carry on.

## 3. Record the outcome

For each source, in one pull request:

- terms unchanged or acceptable: set `tos_reviewed_on` to today's date in the connector file
  (a single line);
- terms changed in a way that needs code or a different `publication` value: make that change in
  the same pull request, with the old and new wording quoted in the description;
- terms now forbid our use: set `publication=Publication.NEVER` or, to stop fetching too, move the
  source to tier `avoid`. This is the kill switch and takes effect on the next build.

Do not bump a date without reading the terms. The date is a statement that a person did.

## 4. Archive and verify

- Save the review date, the terms URL and a one-line summary per source in the pull request (do
  not paste long provider text; link or summarise).
- Run the checks and a snapshot build, then confirm the manifest lists every source you expect and
  none as `tos_review_overdue`:

  ```bash
  uv run pytest -q
  uv run odyssean sources list
  uv run odyssean snapshot build
  ```

- If a provider changed terms after a snapshot was published, follow the correction path in
  THREAT_MODEL T-32: publish a correction note and re-run from the manifest.

## 5. If the non-commercial reading is challenged

Stop publishing the affected sources: set `ODYSSEAN_SNAPSHOT_USE` to empty (unset), which fails
closed and excludes every `aggregate_noncommercial` source on the next build, then ask for written
permission or take legal advice before using them again. ADR-0002 records the residual risk.
