# Odyssean plugin for Claude Code

This repository is also a Claude Code plugin marketplace. The `odyssean` plugin gives Claude Code:

- the read-only [MCP server](mcp.md) (`search_jobs`, `market_stats`, `source_status`), started with `uvx` from GitHub, and
- three skills:
  - `uk-ai-job-market`: answer UK AI, ML and data science hiring questions from your database and read the results correctly.
  - `odyssean-pipeline`: set up and run the local pipeline (`db init`, `employers seed`, `run`, `snapshot build`, `mcp serve`).
  - `odyssean-evals`: the pre-registered evaluation workflow, with the rules never to fabricate labels or edit a decision rule after results exist.

## Install

In Claude Code:

```text
/plugin marketplace add Viraj97-SL/odyssean
/plugin install odyssean@odyssean-plugins
```

The marketplace is named `odyssean-plugins` (see `.claude-plugin/marketplace.json`) and the plugin is `odyssean`, so the install id is `odyssean@odyssean-plugins`. From a shell the same steps are:

```bash
claude plugin marketplace add Viraj97-SL/odyssean
claude plugin install odyssean@odyssean-plugins
```

Claude Code 2.1.275 or later can also do both in one command: `/plugin install odyssean --marketplace Viraj97-SL/odyssean`. Run `/reload-plugins` if the plugin does not appear.

The plugin asks for one setting when you enable it: the absolute path of your Odyssean data directory (the folder that holds `odyssean.db`, `ODYSSEAN_DATA_DIR`). Create and fill the database first, as described in [mcp.md](mcp.md#before-you-connect). The skills then appear as `/odyssean:uk-ai-job-market`, `/odyssean:odyssean-pipeline` and `/odyssean:odyssean-evals`, and Claude also uses them on its own when a request matches their descriptions.

## Requirements

`uv` on your `PATH` (it provides `uvx`) and network access to GitHub the first time the server starts. The server tracks the default branch of this repository. A plugin runs a local process, so read `plugins/odyssean/.mcp.json` before you install.

## Layout

```text
.claude-plugin/marketplace.json
plugins/odyssean/
  .claude-plugin/plugin.json
  .mcp.json
  skills/
    uk-ai-job-market/SKILL.md
    odyssean-pipeline/SKILL.md
    odyssean-evals/SKILL.md
```

To try changes locally: `claude plugin validate .` for the marketplace, `claude plugin validate ./plugins/odyssean` for the plugin, and `claude --plugin-dir ./plugins/odyssean` to load it for one session.

## Sources

Checked on 2026-12-18:

- Plugin manifest and environment variables: <https://code.claude.com/docs/en/plugins-reference>
- Marketplace file and plugin entries: <https://code.claude.com/docs/en/plugins/marketplace-reference.md> and <https://code.claude.com/docs/en/plugin-marketplaces>
- Installing and adding marketplaces: <https://code.claude.com/docs/en/plugins/install.md>
- Skill frontmatter: <https://code.claude.com/docs/en/skills>
