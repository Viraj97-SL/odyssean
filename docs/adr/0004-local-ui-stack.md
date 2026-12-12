# ADR-0004: Local UI stack (FastAPI, Jinja2 and a vendored HTMX)
- Status: Accepted (2026-12-12, maintainer delegated decisions; option A) (accepted after the maintainer approves option A, PLAN-002 open question 4)
- Date: 2026-12-12
- Deciders: Repo maintainer
- Related: [SPEC-002](../specs/SPEC-002-cv-and-matching.md) (FR-30, FR-31, FR-32, section 8.5, NFR-7); [PLAN-002](../plans/PLAN-002.md) (C72 to C80, section 7); [PLAN-003](../plans/PLAN-003.md) (consumes this ADR); [THREAT_MODEL](../THREAT_MODEL.md) T-36 (TB9)

## Context
SPEC-002 needs a minimal local web UI: CV upload and parse report, profile review and edit, privacy and consent status, ranked matches with filters, job detail with evidence in context, and a dismiss or save action. It is loopback-only and single-user (assumption 9). Requirements from section 8.5: runs on a laptop with no build step for the user, no third-party assets, easy to test, small attack surface, one Python service layer shared with the CLI (C69). The UI can read and delete the CV profile, so a web page in the user's browser is an adversary (T-36: DNS rebinding, CSRF, cross-origin fetch, XSS from job or CV text).

Evidence gathered in PLAN-002 section 7 (PyPI JSON API, 2026-12-12): fastapi 0.168.0 (MIT, 2026-12-11), starlette 1.10.0 (BSD-3-Clause), uvicorn 0.56.0 (BSD-3-Clause), python-multipart 0.0.34 (Apache-2.0), jinja2 3.1.6 (BSD-3-Clause, last release March 2025), htmx 2.0.11 (0BSD per npm, vendored). The C01 spike confirmed all of these resolve together with the base dependencies in one `uv lock`.

## Options considered
### Option A: FastAPI, Jinja2 server-rendered templates, HTMX vendored locally
- Pros: Python only, no Node toolchain; we control CSP, Host validation, CSRF and upload limits in a few small middleware pieces; testable with httpx in process and Playwright against localhost; tiny JS surface; the service layer is called identically by CLI and routes.
- Cons: less interactive than an SPA; HTMX is a vendored file we must hash-pin and keep updated; FastAPI pulls starlette and pydantic-adjacent packages (an extra, not the base install).
- Cost: moderate. Risk: low; the failure modes are the standard web ones, and each has a named test in PLAN-002 (C73 to C80).

### Option B: Streamlit or NiceGUI
- Pros: fastest to build a first screen.
- Cons: heavier dependency trees; weaker control over CSP, CSRF and Host checks (T-36 needs all three); awkward to test deterministically; framework lock-in for the pages SPEC-003 will add; Streamlit's own telemetry and websocket model need extra care under "no third-party calls".
- Cost: low to start, higher to harden. Risk: the security controls would be fought for rather than owned.

### Option C: SPA (React or Svelte) with a JSON API
- Pros: richest interaction.
- Cons: Node toolchain and a large transitive supply chain (T-03, T-08), against "no build step"; a second language for contributors; duplicates validation in two places.
- Cost: highest. Risk: supply-chain and maintenance surface out of proportion to a five-page local tool.

## Decision
We propose Option A: it is the only option that keeps the security controls for TB9 in our own few lines of code, needs no build step and keeps the UI a thin layer over the services the CLI already uses. The requirements FR-30 to FR-32 are behavioural and do not depend on this choice; switching later means replacing `src/atalanta/ui/` only.

## Consequences
- Positive: small attack surface; no third-party assets (htmx vendored with a hash manifest and its licence text, C75); the same tests cover CLI and UI behaviour through the service layer.
- Negative / accepted trade-offs: plain server-rendered interactions; we maintain CSRF (stdlib `hmac` and `secrets`) and Host validation ourselves (PLAN-002 assumption 5); jinja2 is mature but releases are infrequent, so advisories need watching.
- Follow-ups and revisit trigger: status moves to Accepted when the maintainer confirms; C73 does not start before that. Revisit if the UI needs live push updates beyond what HTMX polling or SSE handles, or if jinja2 or starlette show unpatched advisories.
