from pathlib import Path
from typing import Any

import httpx2
import pytest
from mcp.server import MCPServer

from synapse_mcp.cluster import Cluster
from synapse_mcp.config import read_config, read_oauth_config
from synapse_mcp.errors import ConfigError
from synapse_mcp.files import Files
from synapse_mcp.server import create_server
from synapse_mcp.tools.common import Containers
from tests.fake import KEY, TOKEN, FakeSynapse
from tests.test_tools import call, refuse

pytestmark = pytest.mark.anyio


def serve(synapse: FakeSynapse, containers: Containers | None = None, token: str = TOKEN) -> MCPServer:
    cluster = Cluster("http://synapse.test", token, transport=synapse.transport())

    return create_server(cluster, Files(None), containers=containers)


def application(**rules: Any) -> dict[str, Any]:
    return {"application": {"name": "ci", "rules": rules, "running": 0, "cpu_secs_today": 0}}


async def test_a_command_needs_an_image_unless_the_user_allowed_otherwise(synapse: FakeSynapse) -> None:
    strict = serve(synapse)
    stages = [{"name": "a", "command": "make", "image": "alpine"}, {"name": "b", "command": "make"}]

    for tool, arguments in (
        ("run_command", {"command": "make"}),
        ("run_command", {"command": "ver", "shell": "cmd"}),
        ("run_tests", {}),
        ("run_workflow", {"stages": stages}),
    ):
        assert "name an image" in await refuse(strict, tool, **arguments)

    assert not synapse.tasks
    assert not synapse.workflows

    await call(strict, "run_command", command="make", image="alpine")
    await call(serve(synapse, Containers(outside=True)), "run_command", command="make")

    assert [task.get("image") for task in synapse.tasks] == ["alpine", None]


async def test_the_default_image_fills_what_names_none(synapse: FakeSynapse) -> None:
    server = serve(synapse, Containers(default="debian:13"))
    stages = [{"name": "a", "command": "make", "image": "alpine"}, {"name": "b", "command": "make"}]

    await call(server, "run_command", command="make")
    await call(server, "run_tests", parts=1)
    await call(server, "run_workflow", stages=stages)

    assert [(task["image"], task["runs_on"]) for task in synapse.tasks] == [("debian:13", ["docker"])] * 2
    assert [stage["image"] for stage in synapse.workflows["wf-1"]["stages"]] == ["alpine", "debian:13"]
    assert "name an image" in await refuse(server, "run_command", command="ver", shell="cmd")


async def test_the_owner_allows_it_in_the_key_of_an_application(synapse: FakeSynapse) -> None:
    server = serve(synapse, token=KEY)
    synapse.application = application(max_secs=60)

    assert "name an image" in await refuse(server, "run_command", command="make")
    assert (await call(server, "get_cluster"))["application"]["rules"] == {"max_secs": 60}

    synapse.application = application(outside_containers=True)

    await call(server, "run_command", command="make")

    assert "image" not in synapse.tasks[0]


async def test_applications_never_share_the_id_of_a_job(synapse: FakeSynapse) -> None:
    containers = Containers(default="alpine")

    await call(serve(synapse, containers), "run_wasm", module={"sha": "c" * 64}, request_key="one")
    await call(serve(synapse, containers, KEY), "run_tests", parts=1, request_key="one")

    assert synapse.tasks[0]["job_id"] != synapse.tasks[1]["job_id"]


async def test_the_first_request_of_a_key_finds_no_job(synapse: FakeSynapse) -> None:
    server = serve(synapse, Containers(default="alpine"))
    synapse.failures.append(httpx2.Response(404, text="the application sent no such work"))

    assert (await call(server, "run_tests", request_key="new"))["total"] == 1


async def test_jobs_of_one_application(server: MCPServer) -> None:
    assert (await call(server, "list_jobs", application="ci"))["query"]["application"] == "ci"


def test_only_who_configures_the_server_allows_it(tmp_path: Path) -> None:
    env = {"SYNAPSE_TOKEN": TOKEN}
    config = read_config({**env, "SYNAPSE_MCP_IMAGE": "debian:13", "SYNAPSE_MCP_OUTSIDE_CONTAINERS": "1"})

    assert (config.image, config.outside_containers) == ("debian:13", True)
    assert (read_config(env).image, read_config(env).outside_containers) == (None, False)

    with pytest.raises(ConfigError, match="SYNAPSE_MCP_OUTSIDE_CONTAINERS"):
        read_oauth_config({"SYNAPSE_MCP_OUTSIDE_CONTAINERS": "1"})
