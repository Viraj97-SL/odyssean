"""Read-only MCP server (SPEC-005 FR-47, FR-48, trust boundary TB12).

Nothing here is imported by the weekly snapshot path, and the MCP SDK itself is imported lazily
inside `odyssean.mcp.server` only, so the default install never loads it (FR-51, NFR-6).
"""
