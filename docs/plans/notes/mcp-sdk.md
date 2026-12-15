# MCP Python SDK (extra `mcp`), L80 dependency note [SPEC-005]

- Package: `mcp` (official MCP Python SDK), pinned range `mcp>=2.3,<3`, locked to 2.3.0.
- Licence, verbatim from the installed `mcp-2.3.0.dist-info/METADATA`: `License: MIT`
  (classifier `License :: OSI Approved :: MIT License`). MIT is compatible with Apache-2.0.
- Requires Python >=3.10. Direct requirements: anyio, httpx2, jsonschema, mcp-types (==2.3.0),
  opentelemetry-api, pydantic, pyjwt[crypto], python-multipart, pywin32 (Windows only),
  sse-starlette, starlette, typing-extensions, typing-inspection, uvicorn.
- New packages added to `uv.lock` by this extra: attrs, jsonschema, jsonschema-specifications,
  mcp, mcp-types, pyjwt, pywin32, referencing, rpds-py, sse-starlette. The rest were already
  locked (for example through the `ui` and `otel` extras).
- Isolation: the package is imported only inside `odyssean.mcp` and the `odyssean mcp serve`
  command body (lazy). The default install, the snapshot path and CLI start-up never import it
  (FR-51, NFR-6); `tests/unit/mcp/test_mcp_isolation.py` checks this.
- Note: the 2.x API (`mcp.server.mcpserver.MCPServer`) replaces the 1.x `FastMCP`; the lower
  bound is deliberately 2.3 so the code below is not run against a 1.x install.
