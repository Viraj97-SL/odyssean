# Trace backend comparison (SPEC-005 FR-30, task L52)

Status: DRAFT, written without network access. Every licence, capability, footprint and retention
claim below is marked "to verify (not checked)": it comes from the author's general knowledge, not
from a licence file, a vendor page or a trial. FR-30 asks for licences "verified from the licence
file, not memory", so this document does not yet satisfy it. L53 (compose trial of the two leading
candidates) is pending and nothing here has been run.

No dependency was added. All three candidates are services (separate processes that Odyssean sends
OTLP spans to), not Python packages; `pyproject.toml` must not gain a trace-backend package before
ADR-0013 is Accepted (T-67, `tests/unit/test_trace_backend_gate.py`).

## What Odyssean sends

OTLP over HTTP from the optional `otel` extra (`opentelemetry-exporter-otlp-proto-http`), only when
`OTEL_EXPORTER_OTLP_ENDPOINT` is set. Spans are named `chat {model}`, `execute_tool {tool}`,
`invoke_agent {agent}` with ids, hashes, token counts, cost and outcome; no prompt or response text
unless `ODYSSEAN_TRACE_CONTENT=redacted` (FR-26). Any backend therefore needs: an OTLP/HTTP
endpoint, tolerance for `gen_ai.*` attributes in Development status, and loopback-only binding with
credentials from the environment in the compose example (T-67).

## Candidates

| | Arize Phoenix | Langfuse | Grafana Tempo (with the Phase 5 Grafana) |
|---|---|---|---|
| Role | LLM observability and evals UI | LLM observability, prompt and eval platform | General trace store; Grafana is the UI |
| Self-host steps | One container or `pip install`; SQLite by default, PostgreSQL optional. To verify (not checked) | Docker Compose with the web app, a worker, PostgreSQL, ClickHouse, Redis and object storage in v3. To verify (not checked) | Tempo container with local disk storage, plus Grafana with a Tempo data source. To verify (not checked) |
| Footprint | Smallest of the three if the single container holds. To verify (not checked) | Largest: several services and databases. To verify (not checked) | Two containers; Grafana is already planned for Phase 5. To verify (not checked) |
| Retention | Whatever the SQLite or PostgreSQL volume holds; policy controls to verify (not checked) | Database-backed; retention settings to verify (not checked) | Block retention set in Tempo config (compactor); simple and documented. To verify (not checked) |
| OTLP ingest | OTLP supported. To verify (not checked) | OTLP endpoint supported. To verify (not checked) | OTLP native (gRPC and HTTP). To verify (not checked) |
| GenAI convention support | Built around OpenInference attributes; mapping of `gen_ai.*` to its UI to verify (not checked) | Maps `gen_ai.*` attributes in its OTLP ingest; which version and names to verify (not checked) | Stores any attribute; no GenAI-specific views, you build queries and panels. To verify (not checked) |
| Licence | Believed source-available (Elastic License 2.0), not OSI-approved. To verify (not checked) | Believed MIT for the core with enterprise features under a separate licence. To verify (not checked) | Believed AGPLv3 (Tempo and Grafana). To verify (not checked) |
| Fit with the licence gate | A source-available licence may fail an OSI-only gate; as a separate process it is not a dependency, but the maintainer decides | Likely passes for the core | AGPL is denied as a dependency; a separate process in a compose example is not a dependency, but the maintainer decides |

## What must be checked (exact list, none done)

1. Licence file of each project at the version pinned in the compose example: Phoenix (repository
   root `LICENSE`), Langfuse (root `LICENSE` and any `ee/` directory licence), Tempo and Grafana
   (`LICENSE`). Record SPDX id, and whether any feature we rely on is outside the open licence.
2. Whether each accepts OTLP/HTTP protobuf on a documented port and path, with auth by header.
3. How each renders `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.usage.*` and the
   `odyssean.*` attributes, and which semantic-conventions version it expects.
4. Minimum self-host footprint: container count, RAM at idle, disk growth per 1000 traces.
5. Retention controls and how to delete a trace; behaviour when the backend is down (spans must
   drop and the run continue, SPEC-005 failure table).
6. Whether the UI or API needs an account or telemetry phone-home, and how to disable it.
7. The official `semantic-conventions-genai` repository: confirm every name in
   `src/odyssean/observability/genai.py` and pin the version in ADR-0013 (the names were checked
   only against the installed `opentelemetry-semantic-conventions` 0.67b1 package).

## Provisional recommendation (PROVISIONAL, not evidence-based)

Trial Phoenix and Tempo with Grafana first (L53), and treat Langfuse as the fallback.

- Tempo with Grafana: Grafana is already in the Phase 5 plan, so the marginal footprint is one
  container, and Tempo is a plain OTLP store with no opinion about GenAI names, which suits
  conventions still in Development. The open question is the AGPL licence, which the maintainer
  must rule on (a separate process, never a dependency).
- Phoenix: lowest effort to get a GenAI-aware trace view with SQLite, good for the per-run
  debugging this phase is about. The open question is its licence.
- Langfuse: richest product but the heaviest self-host for a single-user toolkit; keep as fallback.

This ordering reflects footprint and the Phase 5 plan only. If the licence check shows Phoenix to be
source-available and the maintainer wants OSI-approved services only, the order changes.

## Decision

Not made. The maintainer decides in ADR-0013 at the Phase 3 gate (L54), after L52 verification and
the L53 trial.
