from pathlib import Path

import pytest
from mcp.server import MCPServer

from synapse_mcp.cluster import Cluster
from synapse_mcp.config import read_config
from synapse_mcp.errors import SynapseError
from synapse_mcp.files import Files
from synapse_mcp.server import create_server
from tests.fake import JOIN, NODE_KEY, TOKEN, FakeSynapse
from tests.test_tools import call, refuse

pytestmark = pytest.mark.anyio


async def test_reads_the_cluster_without_the_join_token(server: MCPServer) -> None:
    answer = await call(server, "cluster_get")

    assert answer["url"] == "http://synapse.test"
    assert (answer["email"], answer["max_nodes"], answer["retention_secs"]) == (
        "owner@example.com",
        50,
        86400,
    )
    assert "join_token" not in answer
    assert JOIN not in str(answer)


async def test_add_machine_keeps_the_join_token(server: MCPServer, synapse: FakeSynapse) -> None:
    answer = await call(server, "nodes_add")

    assert answer["join_token_included"] is False
    assert answer["agent"] == "synapse agent --server http://synapse.test --token <JOIN_TOKEN>"
    assert answer["browser"] == "http://synapse.test/join"
    assert answer["reachable_by_other_machines"] is True
    assert JOIN not in str(answer)
    assert synapse.requests == []


async def test_add_machine_gives_the_join_token_when_the_user_allows_it(
    synapse: FakeSynapse, root: Path
) -> None:
    cluster = Cluster("http://127.0.0.1:7878", TOKEN, transport=synapse.transport())
    server = create_server(cluster, Files(root), show_join_token=True)

    answer = await call(server, "nodes_add")

    assert answer["agent"].endswith(f"--token {JOIN}")
    assert answer["join_token_included"] is True
    assert answer["reachable_by_other_machines"] is False


@pytest.mark.parametrize(("value", "shown"), [("1", True), ("", False), ("0", False), ("true", False)])
def test_only_one_value_shows_the_join_token(value: str, shown: bool) -> None:
    env = {"SYNAPSE_TOKEN": TOKEN, "SYNAPSE_MCP_SHOW_JOIN_TOKEN": value}

    assert read_config(env).show_join_token is shown


async def test_drains_and_resumes_a_machine(server: MCPServer, synapse: FakeSynapse) -> None:
    assert await call(server, "nodes_drain", key=NODE_KEY) == {"key": NODE_KEY, "drained": True}
    assert synapse.drained == {NODE_KEY: True}

    assert await call(server, "nodes_resume", key=NODE_KEY) == {"key": NODE_KEY, "drained": False}
    assert synapse.drained == {NODE_KEY: False}


async def test_revokes_a_machine(server: MCPServer, synapse: FakeSynapse) -> None:
    assert await call(server, "nodes_revoke", key=NODE_KEY) == {"key": NODE_KEY, "revoked": True}
    assert synapse.revoked == [NODE_KEY]


@pytest.mark.parametrize("tool", ["nodes_drain", "nodes_resume", "nodes_revoke"])
@pytest.mark.parametrize("key", ["", "0", "desk", "../cluster", "0123456789ab/resume"])
async def test_a_partial_or_bad_key_reaches_no_machine(
    server: MCPServer, synapse: FakeSynapse, tool: str, key: str
) -> None:
    await refuse(server, tool, key=key)

    assert synapse.requests == []


async def test_the_library_checks_the_key(synapse: FakeSynapse) -> None:
    async with Cluster("http://synapse.test", TOKEN, transport=synapse.transport()) as cluster:
        with pytest.raises(SynapseError):
            await cluster.revoke("0")

    assert synapse.requests == []


async def test_an_unknown_machine_is_refused(server: MCPServer) -> None:
    assert "404" in await refuse(server, "nodes_revoke", key="f" * 12)


async def test_no_tool_takes_or_returns_a_password(server: MCPServer) -> None:
    tools = await server.list_tools()

    for item in tools:
        assert "password" not in str(item.input_schema).lower()
        assert "token" not in str(item.input_schema).lower()
