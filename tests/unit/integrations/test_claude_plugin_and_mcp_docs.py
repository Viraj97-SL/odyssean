"""The Claude Code plugin, its marketplace and the MCP integration docs stay true to the code.

Offline and fast: manifests parse and agree with pyproject, skills have valid frontmatter, every
MCP tool and `odyssean` command the docs or skills name exists, and JSON examples parse.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import BaseModel
from sqlalchemy import create_engine
from typer.testing import CliRunner

from odyssean.cli import app
from odyssean.domain.job import RoleFamily, Seniority
from odyssean.mcp import schemas, tools

ROOT = Path(__file__).resolve().parents[3]
PLUGIN_DIR = ROOT / "plugins" / "odyssean"
SKILLS_DIR = PLUGIN_DIR / "skills"
MARKETPLACE = ROOT / ".claude-plugin" / "marketplace.json"
PLUGIN_JSON = PLUGIN_DIR / ".claude-plugin" / "plugin.json"
MCP_JSON = PLUGIN_DIR / ".mcp.json"
DOC_FILES = sorted((ROOT / "docs" / "integrations").glob("*.md"))
SKILL_FILES = sorted(SKILLS_DIR.glob("*/SKILL.md"))
PROSE_FILES = [*DOC_FILES, *SKILL_FILES]
EXPECTED_SKILLS = {"uk-ai-job-market", "odyssean-pipeline", "odyssean-evals"}
DESCRIPTION_LIMIT = 1536  # Claude Code truncates a skill listing entry at this length

FENCE = re.compile(r"^```([a-z]*)[^\n]*\n(.*?)^```", re.M | re.S)
INLINE_CODE = re.compile(r"`([^`\n]+)`")
CLI_MENTION = re.compile(r"\bodyssean((?: [a-z][a-z-]*)+)")
SNAKE_WORD = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
PLACEHOLDER_WORDS = {"set_name", "run_id", "claude_desktop_config", "query_only"}  # not tools


def _json(path: Path) -> dict[str, Any]:
    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _project() -> dict[str, Any]:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = data["project"]
    assert isinstance(project, dict)
    return project


def _code_snippets(text: str) -> list[str]:
    """Fenced blocks plus inline code spans outside them: where commands and names are quoted."""
    fenced = [body for _, body in FENCE.findall(text)]
    outside = FENCE.sub("", text)
    return [*fenced, *INLINE_CODE.findall(outside)]


def _frontmatter(path: Path) -> dict[str, Any]:
    match = re.match(r"^---\n(.*?)\n---\n", path.read_text(encoding="utf-8"), re.S)
    assert match, f"{path} has no frontmatter"
    parsed = yaml.safe_load(match.group(1))
    assert isinstance(parsed, dict)
    return parsed


def _real_tool_names() -> set[str]:
    pytest.importorskip("mcp")
    import anyio

    from odyssean.mcp.server import build_server

    async def listed() -> set[str]:
        return {tool.name for tool in await build_server(create_engine("sqlite://")).list_tools()}

    return anyio.run(listed)


def _known_snake_words() -> set[str]:
    models: list[type[BaseModel]] = [
        schemas.SearchJobsArgs,
        schemas.MarketStatsArgs,
        schemas.JobExcerpt,
        schemas.SearchJobsResult,
        schemas.StatCell,
        schemas.MarketStatsResult,
        schemas.SourceInfo,
        schemas.SourceStatusResult,
    ]
    fields = {name for model in models for name in model.model_fields}
    values = {member.value for enum in (RoleFamily, Seniority) for member in enum}
    return fields | values | set(tools.READ_TABLES) | PLACEHOLDER_WORDS


def test_marketplace_lists_the_plugin() -> None:
    marketplace = _json(MARKETPLACE)
    assert {"name", "owner", "plugins"} <= marketplace.keys()
    assert marketplace["owner"]["name"]
    (entry,) = marketplace["plugins"]
    assert entry["name"] == _json(PLUGIN_JSON)["name"] == "odyssean"
    assert entry["source"] == "./plugins/odyssean"
    assert (ROOT / entry["source"]).is_dir()


def test_plugin_manifest_matches_the_project() -> None:
    manifest = _json(PLUGIN_JSON)
    project = _project()
    assert manifest["version"] == project["version"]
    assert manifest["description"]
    assert manifest["author"]["name"]
    assert manifest["repository"].startswith("https://github.com/")
    assert manifest["homepage"].startswith("https://github.com/")
    assert "Apache License" in (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert manifest["license"] == "Apache-2.0"
    assert "email" not in manifest["author"]


def test_skills_have_frontmatter_and_match_their_directory() -> None:
    assert {path.parent.name for path in SKILL_FILES} == EXPECTED_SKILLS
    for path in SKILL_FILES:
        meta = _frontmatter(path)
        assert meta["name"] == path.parent.name, path
        description = meta["description"]
        assert isinstance(description, str)
        assert description.strip(), path
        assert len(description) <= DESCRIPTION_LIMIT, path


def _mcp_servers() -> dict[str, Any]:
    servers = _json(MCP_JSON)["mcpServers"]
    assert isinstance(servers, dict)
    return servers


def _assert_serves_odyssean(entry: dict[str, Any]) -> None:
    argv = [entry["command"], *entry["args"]]
    assert argv[-3:] == ["odyssean", "mcp", "serve"], argv
    extras = set(_project()["optional-dependencies"])
    for arg in argv:
        match = re.match(r"odyssean\[([a-z-]+)\]", arg)
        if match:
            assert match.group(1) in extras, arg
            assert match.group(1) == "mcp"


def test_plugin_mcp_json_runs_odyssean_mcp_serve() -> None:
    servers = _mcp_servers()
    assert set(servers) == {"odyssean"}
    entry = servers["odyssean"]
    _assert_serves_odyssean(entry)
    assert entry["command"] == "uvx"
    declared = _json(PLUGIN_JSON)["userConfig"]
    for value in entry["env"].values():
        for key in re.findall(r"\$\{user_config\.([A-Za-z0-9_]+)\}", value):
            assert key in declared


def test_mcp_tool_names_in_prose_are_real() -> None:
    real = _real_tool_names()
    assert real == {"search_jobs", "market_stats", "source_status"}
    mentioned: set[str] = set()
    for path in PROSE_FILES:
        text = path.read_text(encoding="utf-8")
        for snippet in _code_snippets(text):
            for word in SNAKE_WORD.findall(snippet):
                assert word in real | _known_snake_words(), f"{path.name}: unknown name {word}"
                mentioned.add(word)
        for qualified in re.findall(r"mcp__[a-z_]*?odyssean__([a-z_]+)", text):
            assert qualified in real, f"{path.name}: unknown tool {qualified}"
    assert real <= mentioned, f"never mentioned: {real - mentioned}"


def _cli_mentions() -> list[tuple[str, list[str]]]:
    found: list[tuple[str, list[str]]] = []
    for path in PROSE_FILES:
        for snippet in _code_snippets(path.read_text(encoding="utf-8")):
            for line in snippet.splitlines():
                if "--transport http" in line:  # `claude mcp add ... odyssean <url>`
                    continue
                found.extend((path.name, m.split()) for m in CLI_MENTION.findall(line))
    return found


def test_every_odyssean_command_in_prose_exists() -> None:
    mentions = _cli_mentions()
    assert len(mentions) >= 20
    runner = CliRunner()
    for name, words in mentions:
        result = runner.invoke(app, [*words, "--help"])
        assert result.exit_code == 0, f"{name}: `odyssean {' '.join(words)}` is not a command"


def test_json_examples_parse_and_serve_odyssean() -> None:
    blocks = [
        (path.name, body)
        for path in DOC_FILES
        for lang, body in FENCE.findall(path.read_text(encoding="utf-8"))
        if lang == "json"
    ]
    assert len(blocks) >= 5
    for name, body in blocks:
        config = json.loads(body)
        root = config.get("mcpServers", config.get("servers"))
        entry = root["odyssean"]
        if "args" in entry:
            _assert_serves_odyssean(entry)
        else:
            assert entry["url"] == "http://127.0.0.1:8765/mcp", name


def test_vscode_uses_the_servers_key() -> None:
    text = (ROOT / "docs" / "integrations" / "mcp.md").read_text(encoding="utf-8")
    vscode = text.split("## VS Code", 1)[1].split("\n## ", 1)[0]
    assert '"servers"' in vscode
    assert '"mcpServers"' not in vscode


def test_docs_list_exactly_the_tables_the_tools_read() -> None:
    text = (ROOT / "docs" / "integrations" / "mcp.md").read_text(encoding="utf-8")
    assert all(f"`{table}`" in text for table in tools.READ_TABLES)
    assert len(tools.READ_TABLES) == 5
