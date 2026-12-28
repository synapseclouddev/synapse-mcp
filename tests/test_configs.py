import json
import re
import tomllib
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).parent.parent
COMMAND = ["uvx", "synapsecloud-mcp"]
CONFIGS = sorted(path for path in (ROOT / "examples").iterdir() if path.suffix in (".json", ".toml"))
SKILLS = sorted(path for path in (ROOT / "skills").iterdir() if path.is_dir())
PLUGIN = sorted(path for path in (ROOT / "plugin").rglob("*") if path.suffix in (".json", ".md"))
MANIFESTS = (
    "plugin/.claude-plugin/plugin.json",
    ".claude-plugin/marketplace.json",
    "server.json",
    "gemini-extension.json",
    "manifest.json",
)
REFUSED = {
    "setup": r"\b(re|un)?install\w*|\bdownload\w*|\bset ?up\b|\bterminal\b|(?<!\S)`?--\w+|&&|\bsudo\b",
    "package manager": r"\b(npm|npx|pnpm|yarn|bun|pip|pipx|uvx?|poetry|brew|apt|cargo|curl|wget|git clone)\b",
    "variable": r"\$|%\w+%|SYNAPSE_(URL|TOKEN|MCP)",
    "secret": r"\b(tokens?|passwords?|secrets?|credentials?|api keys?)\b",
    "file of settings": r"\bsettings?\b|(?<![\w)\]])\.(mcp|env|claude|codex|gemini|cursor|vscode|netrc)\b",
    "agent": r"\b(sub)?agents?\b|\bclaude\b|\b(AGENTS|GEMINI)\.md\b",
    "hook": r"\bhooks?\b|\b(Pre|Post)ToolUse\b|\bSession(Start|End)\b|\bSubagentStop\b|\bUserPromptSubmit\b",
    "character code": r"&#?\w+;",
    "address in code": r"`[^`\n]*(://|\w\.(com|dev|io|org)\b)[^`\n]*`",
}
LOOSE_LINK = r"<(https?|mailto):|\]\[|^\[[^\]]+\]:|(?<!\]\()(https?://|mailto:)"


def refused(text: str) -> dict[str, str]:
    matches = {name: re.search(rule, text, re.IGNORECASE | re.MULTILINE) for name, rule in REFUSED.items()}

    return {name: match.group() for name, match in matches.items() if match}


def servers(path: Path) -> dict[str, Any]:
    text = path.read_text()
    content = tomllib.loads(text) if path.suffix == ".toml" else json.loads(text)
    found: dict[str, Any] = content.get("mcpServers") or content.get("mcp_servers") or content["servers"]

    return found


@pytest.mark.parametrize("path", CONFIGS, ids=lambda path: path.name)
def test_config_starts_this_server(path: Path) -> None:
    server = servers(path)["synapse"]

    assert [server["command"], *server["args"]] == COMMAND
    assert all(value in ("", f"${{{name}:-}}") for name, value in server.get("env", {}).items())
    assert not re.search(r"syn_(admin|session|join)_", path.read_text())


@pytest.mark.parametrize("path", SKILLS, ids=lambda path: path.name)
def test_skill_has_a_header(path: Path) -> None:
    lines = (path / "SKILL.md").read_text().splitlines()

    assert lines[0] == "---"
    assert lines[1] == f"name: {path.name}"
    assert lines[2].startswith("description: ")
    assert lines[3] == "---"


def test_a_release_writes_every_manifest_version() -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    entries = tomllib.loads((ROOT / "platform.toml").read_text())["release"]["version_files"]

    assert {entry["path"] for entry in entries} == set(MANIFESTS)

    for entry in entries:
        assert entry["match"].format(version=version) in (ROOT / entry["path"]).read_text()


def test_manifests_name_the_packaged_version() -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]

    for name in MANIFESTS:
        text = (ROOT / name).read_text()

        assert f'"version": "{version}"' in text
        assert set(re.findall(r"synapsecloud-mcp==([^\s\"]+)", text)) <= {version}


def test_the_plugin_holds_the_same_skills_and_the_hosted_server() -> None:
    plugin = ROOT / "plugin"
    manifest = json.loads((plugin / ".claude-plugin/plugin.json").read_text())
    skills = {path.parent.name: path.read_text() for path in (plugin / "skills").glob("*/SKILL.md")}

    assert skills == {path.name: (path / "SKILL.md").read_text() for path in SKILLS}
    assert manifest["mcpServers"] == {"synapse": {"type": "http", "url": "https://mcp.synapsecloud.dev/mcp"}}
    assert (plugin / "LICENSE").read_text() == (ROOT / "LICENSE").read_text()
    assert not [path for path in plugin.rglob("*") if path.is_symlink()]


@pytest.mark.parametrize("path", PLUGIN, ids=lambda path: path.relative_to(ROOT / "plugin").as_posix())
def test_the_plugin_has_nothing_that_the_directory_refuses(path: Path) -> None:
    text = path.read_text()

    assert refused(text) == {}
    assert path.suffix != ".md" or not re.search(LOOSE_LINK, text, re.MULTILINE)


@pytest.mark.parametrize(
    "text",
    [
        "Install it first",
        "`npm ci`",
        "$SYNAPSE_SHARD",
        "Paste the token",
        "Open .mcp.json",
        "SessionStart",
        "CLAUDE.md",
        "&amp;",
        "`mcp.synapsecloud.dev`",
    ],
)
def test_the_guard_of_the_plugin_finds(text: str) -> None:
    assert refused(text)
