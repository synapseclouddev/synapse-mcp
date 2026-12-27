from pathlib import Path

import pytest

from synapse_mcp.config import read_config, read_http_config
from synapse_mcp.errors import ConfigError

ADMIN = "syn_admin_" + "a" * 64
GATE = "g" * 40


def test_defaults_to_the_hosted_server() -> None:
    config = read_config({"SYNAPSE_TOKEN": ADMIN})

    assert config.url == "https://server.synapsecloud.dev"
    assert config.files is None


def test_tokens_stay_out_of_the_representation() -> None:
    env = {"SYNAPSE_TOKEN": ADMIN, "SYNAPSE_MCP_TOKEN": GATE}

    assert ADMIN not in repr(read_config(env))
    assert GATE not in repr(read_http_config(env))


@pytest.mark.parametrize("token", ["", " ", "syn_join_abc", "${SYNAPSE_TOKEN}", "two words", "a\nb"])
def test_refuses_a_bad_token(token: str) -> None:
    with pytest.raises(ConfigError) as error:
        read_config({"SYNAPSE_TOKEN": token})

    assert not token.strip() or token not in str(error.value)


@pytest.mark.parametrize(
    "url", ["synapse.test", "ftp://a", "http://", "http://u:p@a", "http://a?x=1", "http://a:x"]
)
def test_refuses_a_bad_address(url: str) -> None:
    with pytest.raises(ConfigError):
        read_config({"SYNAPSE_TOKEN": ADMIN, "SYNAPSE_URL": url})


def test_refuses_a_missing_directory(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        read_config({"SYNAPSE_TOKEN": ADMIN, "SYNAPSE_MCP_FILES": str(tmp_path / "missing")})


def test_http_binds_loopback_by_default() -> None:
    config = read_http_config({"SYNAPSE_MCP_TOKEN": GATE})

    assert (config.host, config.port) == ("127.0.0.1", 8765)


@pytest.mark.parametrize("token", ["", "short", ADMIN])
def test_http_needs_a_token_of_its_own(token: str) -> None:
    with pytest.raises(ConfigError):
        read_http_config({"SYNAPSE_TOKEN": ADMIN, "SYNAPSE_MCP_TOKEN": token})


def test_http_needs_names_to_leave_loopback() -> None:
    env = {"SYNAPSE_MCP_TOKEN": GATE}

    with pytest.raises(ConfigError):
        read_http_config(env, host="0.0.0.0")  # noqa: S104

    config = read_http_config({**env, "SYNAPSE_MCP_ALLOWED_HOSTS": "mcp.example.com"}, host="0.0.0.0")  # noqa: S104

    assert config.allowed_hosts == ("mcp.example.com",)


def test_takes_no_token_from_local_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / ".synapse"
    folder.mkdir()
    (folder / "server-7878.key").write_text(ADMIN)
    monkeypatch.setenv("HOME", str(tmp_path))

    with pytest.raises(ConfigError):
        read_config({"HOME": str(tmp_path)})
