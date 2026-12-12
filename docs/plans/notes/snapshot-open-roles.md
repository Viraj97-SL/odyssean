# Snapshot counts open roles (ADR-0008)

CHANGELOG: The weekly Westwatch snapshot now counts open roles in the ISO week (postings live at any point in it), with new postings as a secondary headline figure; the fixed total floor is gone (`ODYSSEAN_SNAPSHOT_MIN_TOTAL` is deprecated: logged and ignored), and publication is refused (exit 3) only when no section clears the 20-posting cell rule. Sections that do not clear are left out of the email (and named there) and the LinkedIn text. `SnapshotData.schema_version` is 2.

## Deviations (for PLAN-001 section 12)
- Decided by the maintainer 2026-12-12; ADR-0008 supersedes the SPEC-001 section 10 floor. SPEC-001 FR-37, FR-38, the section 10 edge case and the section 12 estimate note are amended in place ("Amended 2026-12-12 (ADR-0008)"). PLAN-001 section on configuration still lists `SNAPSHOT_MIN_TOTAL (200)`: not edited here (parallel mode); the orchestrator should drop it.
- "Live" refinement: Adzuna and Reed are search windows and never set `closed_at`, so a posting with no `closed_at` is live until 7 days (`OPEN_GRACE`) after `last_seen_at`; without this, aggregator postings would stay open forever. Not stated in the brief; recorded in ADR-0008.
- Open weeks come from `first_seen_at`, `last_seen_at`, `closed_at`. `closed_at` is cleared on reopening, so a closure later reversed is invisible in past weeks.
- "New" = `coalesce(posted_at, first_seen_at)` in the week and open that week (unchanged stamp rule).
- Row model: `load_rows` expands each posting into one `PostingRow` per open week; `PostingRow` gained `is_new` (default True) and `posting_index` (internal, never serialised). The rolling salary median de-duplicates by `posting_index`.
- `LowSampleError` / `require_sample_floor` replaced by `NothingToPublishError` / `require_publishable`. Headline chart has a fourth row ("New this week") with type scaled down.

## Changed test assertions (spec change)
- tests/integration/test_snapshot_aggregates_only.py `test_aggregates_reconcile_and_exclude_duplicates`: `n_postings` 55 -> 77 (open roles include the 22 seen on 2 Dec, still live); `role_family.total` 55 -> 77; location cells London 30 -> 52, Rest of UK 25 unchanged; `n_postings_prev_week` 22 unchanged; new assertions `n_new == 55`, `n_new_prev_week == 22`.
- tests/integration/test_snapshot_cli.py: `test_low_sample_below_floor_refuses_and_writes_nothing` (120 postings, exit 3, "floor") replaced by `test_small_week_publishes_the_sections_that_clear` (exit 0) and `test_nothing_clearing_the_cell_rule_refuses_and_writes_nothing` (12 postings, exit 3, "no section"); `test_run_weekly_builds_the_snapshot_and_dry_runs_the_send` now expects "no section" instead of "floor"; new `test_min_total_is_ignored_with_a_warning`; two docstrings reworded.
- Other snapshot tests (manifest, outputs, validation gate) pass unchanged except where noted in the commit; new tests in tests/unit/snapshot/test_open_roles.py.

## Follow-ups
- Record lifecycle history so reopened postings keep their past weeks.
- Revisit the 7-day staleness bound after the first real weeks.
- `docs/assets/sample-snapshot/` regenerated with scripts/build_sample_snapshot.py (synthetic data).
