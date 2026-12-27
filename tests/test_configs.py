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


def test_manifests_name_the_packaged_version() -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    files = (
        "plugin/.claude-plugin/plugin.json",
        ".claude-plugin/marketplace.json",
        "server.json",
        "gemini-extension.json",
        "manifest.json",
    )

    for name in files:
        text = (ROOT / name).read_text()

        assert f'"version": "{version}"' in text
        assert set(re.findall(r"synapsecloud-mcp==([0-9.]+)", text)) <= {version}


def test_the_plugin_holds_the_same_skills_and_the_hosted_server() -> None:
    plugin = ROOT / "plugin"
    manifest = json.loads((plugin / ".claude-plugin/plugin.json").read_text())
    skills = {path.parent.name: path.read_text() for path in (plugin / "skills").glob("*/SKILL.md")}

    assert skills == {path.name: (path / "SKILL.md").read_text() for path in SKILLS}
    assert manifest["mcpServers"] == {"synapse": {"type": "http", "url": "https://mcp.synapsecloud.dev/mcp"}}
    assert (plugin / "LICENSE").read_text() == (ROOT / "LICENSE").read_text()
    assert not [path for path in plugin.rglob("*") if path.is_symlink()]
