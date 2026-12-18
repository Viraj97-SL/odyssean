# MCP server security checklist [SPEC-005 FR-48, AC-50, T-64]

Source: OWASP MCP Security Cheat Sheet, https://cheatsheetseries.owasp.org/cheatsheets/MCP_Security_Cheat_Sheet.html.
Verified 2026-12-17: the URL returns HTTP 200, the page title is "MCP Security - OWASP Cheat Sheet
Series" (H1 "MCP (Model Context Protocol) Security Cheat Sheet"), and the 13 numbered best-practice
headings were read from the raw page HTML (not a model summary). They match the rows below; the
OWASP wording is "Sandbox and Isolate MCP Servers" (3), "Multi-Server Isolation & Cross-Origin
Protection" (8) and "Data Minimization & Host-Boundary Tokenization" (13). Other sections are
Introduction, Architecture Overview, Key Risks, Do's and Don'ts and References. Row 13 covers the
minimisation half only; the body text of the host-boundary tokenization half has not been assessed.

Scope: the server is read-only, local, has three fixed tools, and exposes no CV, profile or consent data.
Items about payment, multi-server gateways and message signing do not apply to a single local read-only server.

| OWASP item | Control here | Status | Named test |
|---|---|---|---|
| 1. Principle of least privilege | Read-only database handle (SQLite `mode=ro` plus `query_only`, Postgres read-only session); table allow-list; no CV store path | Done | tests/unit/mcp/test_readonly_handle.py::test_sqlite_handle_refuses_writes; tests/unit/mcp/test_tools_readonly.py::test_tables_reachable_through_the_tools_are_the_job_and_snapshot_tables |
| 2. Tool description and schema integrity (pin definitions by hash) | SHA-256 over names, descriptions and schemas; the server refuses to start on a mismatch | Done | tests/unit/mcp/test_transport_and_owasp.py::test_tool_list_hash_matches_pin |
| 3. Sandbox and isolate local servers | Runs as the user's own process with no network tool and no file argument; OS-level sandboxing (container, AppContainer) is left to the client or user | Partly done | tests/unit/mcp/test_tools_readonly.py::test_no_cv_store_and_no_network_access_in_the_package |
| 4. Human in the loop for sensitive actions | No sensitive action exists: three read-only tools annotated `readOnlyHint` | Not applicable | tests/unit/mcp/test_tool_surface.py::test_three_read_only_tools_no_url_argument |
| 5. Input and output validation, no arbitrary URL fetch | Pydantic schemas with caps, `extra=forbid`, URL and control characters refused; bound SQL parameters; excerpts capped and PII-stripped; no fetch tool | Done | tests/unit/mcp/test_transport_and_owasp.py::test_argument_schemas_cap_and_reject; tests/unit/mcp/test_tools_readonly.py::test_excerpts_are_short_and_pii_stripped |
| 6. Authentication, authorization and transport (localhost bind, Origin and Host) | stdio default; optional HTTP flag off by default, loopback bind only, exact-port Host and Origin allow-lists, body cap. No authentication on the HTTP transport: any local process can connect | Partly done | tests/unit/mcp/test_http_guards_and_checklist.py::test_http_guards_and_checklist; tests/unit/mcp/test_http_guards_and_checklist.py::test_bind_host_must_be_loopback |
| 7. Optional message-level integrity | Single local hop over stdio or loopback; no signing | Not applicable | tests/unit/mcp/test_http_guards_and_checklist.py::test_bind_host_must_be_loopback |
| 8. Multi-server isolation | The server exposes data only and never reads another server's output; the client owns cross-server policy | Not applicable | tests/unit/mcp/test_tool_surface.py::test_three_read_only_tools_no_url_argument |
| 9. Supply chain | SDK is an optional extra, pinned range and lockfile, licence recorded in docs/plans/notes/mcp-sdk.md; pip-audit runs in CI | Done | tests/unit/mcp/test_mcp_isolation.py::test_cli_and_snapshot_import_no_mcp |
| 10. Monitoring, logging and auditing | Logs go to stderr only, JSON, redacted; no argument values or posting text logged; database errors are logged by type | Done | tests/unit/mcp/test_transport_and_owasp.py::test_stdio_stdout_is_protocol_only_and_logs_go_to_stderr |
| 11. Consent and installation security | The user registers the server themselves; a changed tool list stops start-up until the pin is reviewed | Done | tests/unit/mcp/test_transport_and_owasp.py::test_tool_list_hash_matches_pin |
| 12. Prompt injection via tool return values | Results carry a static untrusted-data notice, excerpts only, no raw HTML; descriptions are static. Filtering is not a guarantee: the client must still treat results as data | Partly done | tests/unit/mcp/test_tools_readonly.py::test_schema_readonly_no_url_no_cv |
| 13. Data minimisation | Allow-listed result fields; suppressed or under-minimum cells carry no value or count; error messages are not returned | Done | tests/unit/mcp/test_tools_readonly.py::test_market_stats_never_exposes_suppressed_cells |
