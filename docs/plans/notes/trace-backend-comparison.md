# Trace backend comparison (SPEC-005 FR-30, task L52)

Status: DRAFT. Licences were verified on 2026-12-17 from each project's `LICENSE` file through the
GitHub API (see "Licence verification" below). Every other claim (self-host steps, footprint, retention,
OTLP ingest, GenAI support) is still marked "to verify (not checked)": it comes from the author's
general knowledge, not from a vendor page or a trial. L53 (compose trial of the two leading candidates)
is pending and nothing here has been run.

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
| Licence | Elastic License 2.0 (ELv2), source-available, not OSI-approved; forbids offering it as a hosted service and bypassing licence-key features (verified 2026-12-17) | MIT Expat outside `ee/`, `web/src/ee/`, `worker/src/ee/`, `packages/shared/src/server/ee/`; those directories are under a commercial enterprise licence, so open core (verified 2026-12-17) | AGPL-3.0 for Tempo and Grafana; Grafana has Apache-2.0 subdirectories (its client packages), the server stays AGPL (verified 2026-12-17) |
| Fit with the licence gate | ELv2 fails an OSI-only gate; as a separate process it is not a dependency, but the maintainer decides | The MIT core passes; features under `ee/` do not and must not be relied on | AGPL-3.0 is denied as a dependency; a separate process in a compose example is not a dependency, but the maintainer decides |

## Licence verification (verified 2026-12-17)

Read from each repository's root `LICENSE` file (and `ee/LICENSE` or `LICENSING.md` where named) via the
GitHub contents API. GitHub's own licence detector returns NOASSERTION for the three open-core projects
because the files combine licences, which is why the files were read instead.

| Project | Licence of the main code | Open-core or restricted parts | Source |
|---|---|---|---|
| Arize Phoenix | Elastic License 2.0 (not OSI-approved) | Whole repository is ELv2; no MIT core | https://github.com/Arize-ai/phoenix/blob/main/LICENSE |
| Langfuse | MIT Expat | `ee/` and `*/src/ee/` directories under a commercial enterprise licence ("open core") | https://github.com/langfuse/langfuse/blob/main/LICENSE, https://github.com/langfuse/langfuse/blob/main/ee/LICENSE |
| Grafana Tempo | AGPL-3.0 | None found in the root licence | https://github.com/grafana/tempo/blob/main/LICENSE |
| Grafana | AGPL-3.0-only by default | Some client packages and `packaging/` are Apache-2.0 | https://github.com/grafana/grafana/blob/main/LICENSING.md |
| Jaeger | Apache-2.0 | None found | https://github.com/jaegertracing/jaeger/blob/main/LICENSE |
| SigNoz | MIT Expat | `ee/` and `cmd/enterprise/` under a commercial enterprise licence ("open core") | https://github.com/SigNoz/signoz/blob/main/LICENSE |

Consequences for the gate: only Jaeger is wholly permissive. Langfuse and SigNoz are MIT outside their
`ee/` trees. Phoenix is source-available (ELv2), and Tempo and Grafana are AGPL-3.0. Jaeger and SigNoz were
not in the original candidate table and have not been assessed for footprint or GenAI support.

## What must be checked (exact list, none done)

1. Licence file of each project (DONE 2026-12-17, see "Licence verification"). Still open: re-check at the
   version pinned in the compose example, and whether any feature we rely on sits under `ee/`.
2. Whether each accepts OTLP/HTTP protobuf on a documented port and path, with auth by header.
3. How each renders `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.usage.*` and the
   `odyssean.*` attributes, and which semantic-conventions version it expects.
4. Minimum self-host footprint: container count, RAM at idle, disk growth per 1000 traces.
5. Retention controls and how to delete a trace; behaviour when the backend is down (spans must
   drop and the run continue, SPEC-005 failure table).
6. Whether the UI or API needs an account or telemetry phone-home, and how to disable it.
7. The official `semantic-conventions-genai` repository: confirm every name in
   `src/odyssean/observability/genai.py` and pin the version in ADR-0013 (DONE 2026-12-17: all names
   confirmed against `semantic-conventions-genai` v0.1.0; see `genai.py`).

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

## Image tags in deploy/grafana (verified 2026-12-17)

The compose example names no host besides loopback, which `tests/unit/deploy/test_grafana_pack.py` enforces, so its tag sources are recorded here:

- `postgres:18.1` exists. 18.7 is the newest 18.x patch. https://hub.docker.com/v2/repositories/library/postgres/tags/18.1
- `grafana/grafana-oss:12.4.3` exists. The previous pin, 12.3.0, does not (HTTP 404). https://hub.docker.com/v2/repositories/grafana/grafana-oss/tags/12.4.3
