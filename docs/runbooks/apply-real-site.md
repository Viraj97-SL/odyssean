# Runbook: real-site check for assisted apply (maintainer only, outside CI)

Status: written, not yet run. The first real-site run is a maintainer task (PLAN-003 A66, SPEC-003
rollout step 4). Nothing in this document is automated and no CI job runs it.

## Ground rules (non-negotiable)

1. A human clicks Submit. The tool fills an approved draft and stops; there is no submit command and
   none may be added. If you do not want to submit, run `odyssean apply abandon`.
2. No automation against LinkedIn or Indeed, ever. Greenhouse, Lever and Ashby only, and only for a
   posting you really intend to apply for.
3. No CAPTCHA bypass, solver or stealth. If a challenge appears the tool stops (`blocked_captcha`);
   you finish by hand in the open browser or abandon.
4. No real ATS host in tests, fixtures or CI. The test guard (`tests/mock_ats/guard.py`, A17) fails
   any test that reaches a non-local host, and `tests/unit/apply/test_no_real_ats_in_ci.py` fails if
   a workflow names one. Real-site checking happens only on your machine, by hand.
5. One application in flight, within the daily and per-employer caps. Do not loosen them for a test.
6. Keep real content out of the repository: no posting text, screenshots, personal data, answer
   values or real posting URLs in commits, issues, PRs or LEARNINGS.

## Before you start

- Install the extra and browser: `uv sync --extra apply`, then `odyssean apply doctor` (read-only;
  it shows the pinned Playwright and Chromium versions and warns if the browser build is stale; it
  never updates anything).
- Enable the feature in your own config only (`features.assisted_apply = true`), and read and
  acknowledge the responsible-use notice in a terminal.
- Make sure the posting host is in your allowlist (`odyssean.toml`); a host outside it is refused
  with exit 3.
- Use a throwaway browser profile (the default). Do not point the tool at your daily profile.

## Per adapter checklist

Do each adapter separately, on one posting, and write the outcome in a PR using the
`apply-real-site-check` template (`.github/PULL_REQUEST_TEMPLATE/apply-real-site-check.md`).

### Greenhouse (first; schema comes from the public questions endpoint)
- [ ] `odyssean apply plan <job-id>` maps the visible fields; unmapped fields are `needs_user`
- [ ] Sensitive categories (EEO, disability, veteran) are left for you, never filled
- [ ] CV upload field accepts the generated PDF; the file name carries no personal data you did not intend
- [ ] After `apply approve`, `apply open <id> --fill` opens a visible browser and fills only approved values
- [ ] You review the page, press Submit yourself, then `apply mark-submitted <id>`
- [ ] Confirmation evidence matches or does not; record `submit_unconfirmed` honestly if unclear

### Lever (no public schema: `plan` stops with the manual link)
- [ ] Confirm the stop and the manual link behave as documented; fill by hand
- [ ] Note any layout change in LEARNINGS if the adapter is later extended

### Ashby (same as Lever)
- [ ] Confirm the stop and the manual link; fill by hand
- [ ] Note any layout change in LEARNINGS

## While it runs

- Stay at the keyboard. Watch the page: honeypots, hidden fields, a login wall or an unexpected
  redirect should make the tool stop (`unsupported_form`, `blocked_captcha`) rather than push on.
- Never click Submit while a validation error, a challenge or an odd field is showing; abandon instead.
- If the tool does anything you did not approve, stop, run `odyssean apply abandon <id>`, keep the
  audit (`odyssean apply audit <id>`) and open a security issue without real content.

## After

- `odyssean apply audit verify <id>` must pass (hash chain intact).
- Record the status as you know it: `mark-submitted` (shown as user attested) or `abandon`. Use
  `apply outcome` only for what the employer later tells you.
- Drift notes go to `docs/LEARNINGS.md`: what changed (field label, order, widget), in generic words,
  with no employer or posting content. Then fix the adapter with a synthetic fixture (A18 to A20
  style), never a copy of the real page.
- If an adapter misbehaves, disable it (`apply.adapters.<ats>.enabled = false`); its jobs then show
  "apply manually".

## Evidence this runbook relies on

- Zero POSTs before the human click: `tests/e2e/apply/test_never_submits.py` (CI, localhost mock only).
- Static proofs (no submit API, guard verb set, launch args, denylist): the `apply-safety` CI job.
- Real-site behaviour is not covered by any of these; this runbook is the only check of it.
