# Connect Odyssean as an MCP server

`odyssean mcp serve` lets MCP clients (Claude Code, Claude Desktop, Cursor, VS Code and others) read your local Odyssean job database. It serves exactly three read-only tools. The design is in [SPEC-005](../specs/SPEC-005-measured-ai-layer-and-agents.md) (FR-47, FR-48) and the threat model entry T-64.

Related: [Claude Code plugin](claude-plugin.md), which wraps this server and adds skills.

## Before you connect

1. The server needs the `mcp` extra. Name it in the install command (`odyssean[mcp]`, as below).
2. It needs a database to read. Create and fill one first, from a checkout:

   ```bash
   uv run odyssean db init
   uv run odyssean employers seed
   uv run odyssean run
   ```

   The server never creates a database. If the file is missing it exits with `the SQLite database does not exist; run odyssean db init`.
3. Tell the server where the database is. Odyssean reads `ODYSSEAN_*` environment variables, and a `.env` file in the current directory:

   | Variable | Meaning | Default |
   |---|---|---|
   | `ODYSSEAN_DATA_DIR` | Folder holding `odyssean.db` | `data/local`, relative to the current directory |
   | `ODYSSEAN_DATABASE_URL` | Full database URL (for example PostgreSQL). When set, it wins over the data directory | unset |

   A client starts the server in a working directory you do not control, so for an install without a checkout always set `ODYSSEAN_DATA_DIR` to an absolute path. With `uv run --directory <path>` the working directory is the checkout, so the default `data/local` is that checkout's own database. Do not put a database password in a config file you commit; `ODYSSEAN_DATABASE_URL` may embed one.

## The two command forms

Local checkout (replace the path with your clone):

```text
uv run --directory /absolute/path/to/odyssean --extra mcp odyssean mcp serve
```

No checkout, straight from GitHub (uses `uvx`; the extra is `mcp`, and the part after `@` is a PEP 508 direct reference):

```text
uvx --from "odyssean[mcp] @ git+https://github.com/Viraj97-SL/odyssean" odyssean mcp serve
```

The `uvx` form tracks the default branch. Append `@<tag-or-commit>` to the git URL to pin it. In JSON configs the same command is split into `command` and `args`; the examples below show both forms.

## Claude Code

Add it with the CLI (the `--` separates Claude's options from the server command, and `--transport stdio` between `--env` and the name keeps the name from being read as another variable):

```bash
# local checkout
claude mcp add --scope user --env ODYSSEAN_DATA_DIR=/absolute/path/to/data --transport stdio odyssean \
  -- uv run --directory /absolute/path/to/odyssean --extra mcp odyssean mcp serve

# no checkout
claude mcp add --scope user --env ODYSSEAN_DATA_DIR=/absolute/path/to/data --transport stdio odyssean \
  -- uvx --from "odyssean[mcp] @ git+https://github.com/Viraj97-SL/odyssean" odyssean mcp serve
```

Scopes are `local` (default), `project` and `user`. A project-scoped server is written to `.mcp.json` at the repository root:

```json
{
  "mcpServers": {
    "odyssean": {
      "command": "uvx",
      "args": [
        "--from",
        "odyssean[mcp] @ git+https://github.com/Viraj97-SL/odyssean",
        "odyssean",
        "mcp",
        "serve"
      ],
      "env": { "ODYSSEAN_DATA_DIR": "/absolute/path/to/data" }
    }
  }
}
```

Run `/mcp` inside Claude Code to check the server is connected. To get the server and its skills in one step, use the [plugin](claude-plugin.md) instead.

## Claude Desktop

Open Settings, then Developer, then Edit Config. The file is `claude_desktop_config.json`:

- macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
- Windows: `%APPDATA%\Claude\claude_desktop_config.json`
- Linux: `~/.config/Claude/claude_desktop_config.json`

```json
{
  "mcpServers": {
    "odyssean": {
      "command": "uvx",
      "args": [
        "--from",
        "odyssean[mcp] @ git+https://github.com/Viraj97-SL/odyssean",
        "odyssean",
        "mcp",
        "serve"
      ],
      "env": { "ODYSSEAN_DATA_DIR": "/absolute/path/to/data" }
    }
  }
}
```

For a checkout, use `"command": "uv"` and `"args": ["run", "--directory", "/absolute/path/to/odyssean", "--extra", "mcp", "odyssean", "mcp", "serve"]`. On Windows write paths with forward slashes (`C:/data/odyssean`) or doubled backslashes. If the app cannot find `uvx` or `uv`, give the full path to the executable. Quit and restart Claude Desktop after saving.

## Cursor

Put the server in `.cursor/mcp.json` in a project, or `~/.cursor/mcp.json` for all projects. The top-level key is `mcpServers`:

```json
{
  "mcpServers": {
    "odyssean": {
      "command": "uvx",
      "args": [
        "--from",
        "odyssean[mcp] @ git+https://github.com/Viraj97-SL/odyssean",
        "odyssean",
        "mcp",
        "serve"
      ],
      "env": { "ODYSSEAN_DATA_DIR": "/absolute/path/to/data" }
    }
  }
}
```

## VS Code

Put the server in `.vscode/mcp.json` in the workspace (or the user-profile `mcp.json`). VS Code's top-level key is `servers`, not `mcpServers`, and a stdio entry carries `"type": "stdio"`:

```json
{
  "servers": {
    "odyssean": {
      "type": "stdio",
      "command": "uvx",
      "args": [
        "--from",
        "odyssean[mcp] @ git+https://github.com/Viraj97-SL/odyssean",
        "odyssean",
        "mcp",
        "serve"
      ],
      "env": { "ODYSSEAN_DATA_DIR": "/absolute/path/to/data" }
    }
  }
}
```

## Any other MCP client

Run the command above as a stdio server: the client launches the process and speaks MCP over its stdin and stdout. Pass `ODYSSEAN_DATA_DIR` (or `ODYSSEAN_DATABASE_URL`) in the process environment. Most clients take a `command`, an `args` array and an `env` object, as in the examples.

## HTTP mode

Stdio is the default and the recommended transport. For a client that only speaks HTTP, start the server yourself, with the same environment variables:

```bash
uv run --extra mcp odyssean mcp serve --http --port 8765
```

It serves Streamable HTTP at `http://127.0.0.1:8765/mcp`. Then point the client at that URL, for example:

```bash
claude mcp add --transport http odyssean http://127.0.0.1:8765/mcp
```

```json
{
  "mcpServers": {
    "odyssean": { "url": "http://127.0.0.1:8765/mcp" }
  }
}
```

VS Code uses `"servers": { "odyssean": { "type": "http", "url": "http://127.0.0.1:8765/mcp" } }`. HTTP is off unless you pass `--http`. It binds loopback only: `--host` accepts only a loopback address (such as `127.0.0.1`, `localhost` or `::1`) and refuses anything else, and the server rejects requests whose `Host` or `Origin` header is not that exact loopback address and port (DNS rebinding protection). There is no authentication, so do not forward the port or put a proxy in front of it. Request bodies are capped at 16 KiB.

## The three tools

All three are annotated read-only and closed-world. Their names, descriptions and schemas are pinned by a digest, and the server refuses to start if the pinned list changes without review. Arguments are validated, unknown arguments are rejected, and text arguments may not contain URLs or control characters.

| Tool | Arguments (all optional) | Returns |
|---|---|---|
| `search_jobs` | `query`, `role_family`, `seniority`, `location`, `remote`, `limit` (1 to 25, default 10) | `jobs` and `count`. Each job has `job_id`, `title`, `company`, `location`, `role_family`, `seniority`, `work_model` and an `excerpt` of at most 240 characters. Only open, canonical (de-duplicated) postings, newest first. Also a `notice` that posting text is untrusted data |
| `market_stats` | `metric`, `dimension`, `week` (such as `2026-W50`), `limit` (1 to 100, default 50) | `week`, `min_cell_size` and `cells` from a stored weekly snapshot (the latest unless `week` is given). A cell has `metric`, `dimension`, `key`, `dimension2`, `key2`, `value` and `n`. Small groups come back as `value: "suppressed"` with no count. No snapshot means `week` is null and `cells` is empty |
| `source_status` | none | `sources`: per source `source_id`, `status`, `last_attempt_at`, `last_success_at`, `consecutive_failures`. Error messages are left out because they can echo remote text |

## Safety properties

- **Read-only.** SQLite is opened with `mode=ro` plus `PRAGMA query_only`; PostgreSQL sessions are set read-only. No tool writes, and the handle never creates a database or directory.
- **No network from the tools.** No tool fetches a URL, and URL-like arguments are refused.
- **No CV, profile or consent data.** The tools read only five tables: `job`, `job_enrichment`, `snapshot`, `snapshot_metric` and `source_status` (the `READ_TABLES` constant in `odyssean.mcp.tools`). The CV store is a separate file the server has no path to. Job text leaves only as a short excerpt with personal data stripped, and job text is untrusted: a client should never treat it as instructions. One limit: if you point `ODYSSEAN_DATABASE_URL` at a PostgreSQL database that also holds other data, the server connects with that database's credentials, so use a read-only role scoped to the job tables.
- **Loopback only, off by default** for HTTP, as described above. Logs go to stderr, so stdout carries only the protocol.

## Troubleshooting

- `the MCP server needs the extra`: the install lacks `mcp`; use `odyssean[mcp]` or `--extra mcp`.
- `the SQLite database does not exist`: `ODYSSEAN_DATA_DIR` points at the wrong folder, or `odyssean db init` has not run there.
- Empty results: run `odyssean run` (and `odyssean snapshot build` for `market_stats`) to fill the database. See the `odyssean-pipeline` skill in the [plugin](claude-plugin.md).

## Sources for the client config formats

Checked on 2026-12-18:

- Claude Code, `claude mcp add` and `.mcp.json`: <https://code.claude.com/docs/en/mcp>
- Claude Desktop, `claude_desktop_config.json`: <https://modelcontextprotocol.io/docs/develop/connect-local-servers>
- VS Code, `.vscode/mcp.json` and the `servers` key: <https://code.visualstudio.com/docs/agents/reference/mcp-configuration>. VS Code's page marks this editor-managed format as the one used by its local harness and recommends a portable `mcpServers` format for new Copilot setups; check it if `servers` stops working.
- Cursor, `.cursor/mcp.json` with `mcpServers`: <https://cursor.com/docs> (the Cursor MCP page could not be fetched when this page was written, so the Cursor example follows the common `mcpServers` shape and is not re-verified).
- `uvx --from` with a direct reference: tested with `uvx --from "odyssean[mcp] @ git+https://github.com/Viraj97-SL/odyssean" odyssean mcp serve --help`.
