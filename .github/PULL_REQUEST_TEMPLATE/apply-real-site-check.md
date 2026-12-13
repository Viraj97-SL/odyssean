## Real-site check: <adapter> (maintainer only, run by a human outside CI)

Runbook: docs/runbooks/apply-real-site.md. This PR records one manual check. It must not contain
screenshots, posting text, personal data, application values or ATS URLs of real postings.

- Adapter: greenhouse / lever / ashby (strike out the others)
- Date and tool version (`odyssean --version`, `odyssean apply doctor` output):
- Browser build from `apply doctor`:

### Before
- [ ] `features.assisted_apply` is on in my own config only, and the notice is acknowledged
- [ ] The posting is one I genuinely intend to apply for, on a host in my allowlist
- [ ] Browser is a throwaway profile, visible, and I am watching it

### During (a human did every click that matters)
- [ ] `apply plan`, `apply approve`, `apply open --fill` ran in that order
- [ ] I read the review pack and every filled value before pressing anything
- [ ] I pressed Submit myself, or chose not to and ran `apply abandon`
- [ ] No CAPTCHA was solved, bypassed or retried by the tool; a challenge made the tool stop
- [ ] Zero requests the tool made were POSTs I did not initiate through my own click

### After
- [ ] `apply audit verify` passes
- [ ] Status recorded as I know it (`mark-submitted` or `abandon`), not guessed
- [ ] Drift notes (selector, label or flow changes) added to docs/LEARNINGS.md without real content
- [ ] Adapter fixtures or rules updated from the drift, using synthetic stand-ins only
- [ ] Adapter left enabled / disabled (`apply.adapters.<ats>.enabled`), with the reason:

### Never
- [ ] I did not run this against LinkedIn or Indeed, and nothing here automates them
- [ ] No CI job, test or fixture in this PR references a real ATS host
