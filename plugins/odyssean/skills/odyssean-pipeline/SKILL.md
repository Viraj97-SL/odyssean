---
name: odyssean-pipeline
description: Set up and run the local Odyssean pipeline that fills the job database, covering how to create the database, seed employers, ingest and process postings, build the weekly snapshot and serve the read-only MCP server. Use when the user wants to refresh data, fix an empty database, or run Odyssean for the first time.
---

# Run the Odyssean pipeline locally

Run commands from the repository checkout with `uv run odyssean ...` (add `--extra mcp` for `mcp serve`). If Odyssean is installed as a tool, drop `uv run`. Check any option with `odyssean <command> --help` before using it.

## Where the data lives

`ODYSSEAN_DATA_DIR` (default `data/local`, relative to the current directory) holds `odyssean.db`. `ODYSSEAN_DATABASE_URL` selects PostgreSQL instead (needs the `postgres` extra). `odyssean config show` prints the effective configuration with secrets redacted. The MCP server must see the same values as the pipeline.

## First run

1. `odyssean db init` creates the schema in an empty database. It is a no-op once the schema exists. After upgrading Odyssean use `odyssean db migrate`.
2. `odyssean employers seed` imports the bundled starter list of public ATS boards (safe to repeat). Add your own with `odyssean employers add` or `odyssean employers import`; `odyssean employers list` shows what is registered.
3. `odyssean sources list` shows each source's tier, whether it is enabled and its terms-of-service review age. `odyssean sources enable <source_id>` turns on an opt-in source and refuses `avoid`-tier sources; do not work around that. `odyssean sources check [source_id]` fetches a tiny sample and stores nothing.
4. Fetch and process:
   - `odyssean run` does ingest and process in one go. `--source <id>` limits it to one source (repeatable). `--dry-run` stores nothing.
   - Or in two steps: `odyssean ingest` (network; stores raw postings with PII stripped and normalises them) then `odyssean process` (no network; normalise, de-duplicate, enrich). `odyssean process --from clean` skips the raw stage.
5. Check the result with `odyssean report last` and `odyssean runs list`; `odyssean runs show <run_id>` works while a run is going. `odyssean run --resume <run_id>` continues a failed run without refetching finished sources.

## Weekly snapshot

- `odyssean snapshot build` builds the email, charts and manifest for an ISO week (`--week 2026-W50`). Figures for small groups are suppressed; do not lower `--min-cell` or pass `--override-min-cell` unless the user explicitly asks.
- `odyssean snapshot send` is a dry run unless `--confirm` is given. Never pass `--confirm`, and never run `odyssean run --weekly --confirm`, unless the user has asked in this conversation to send the email.
- `odyssean run --weekly --dry-run` fetches and prints counts only.

## Serve the data to a tool

`odyssean mcp serve` serves three read-only tools over stdio. `--http` serves Streamable HTTP on loopback only (`--host 127.0.0.1 --port 8765`). Stdout is the protocol channel, so run it from a client's MCP configuration, not interactively. See `docs/integrations/mcp.md` in the repository for client configs. Once it is connected, the `uk-ai-job-market` skill explains how to read its results.

## Rules

- Ingest talks to third-party sites. Respect the source policy output of `odyssean sources list`, and do not enable or force a source the tool refuses.
- Do not commit `.env`, the database or anything under the data directory.
- Run long commands in the foreground and report the exit code. A non-zero exit is a real failure: read the message, do not retry in a loop.
