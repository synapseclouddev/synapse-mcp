import httpx2
import pytest
from mcp.server import MCPServer

from synapse_mcp.cluster import Cluster
from synapse_mcp.files import Files
from synapse_mcp.server import create_server
from tests.fake import KEY, TOKEN, FakeSynapse
from tests.test_tools import call, refuse

pytestmark = pytest.mark.anyio


def serve(synapse: FakeSynapse, token: str = TOKEN) -> MCPServer:
    return create_server(Cluster("http://synapse.test", token, transport=synapse.transport()), Files(None))


async def test_a_command_runs_with_or_without_a_container(synapse: FakeSynapse) -> None:
    server = serve(synapse, KEY)

    await call(server, "jobs_run", command="make")
    await call(server, "jobs_run", command="make", image="alpine")

    assert [task.get("image") for task in synapse.tasks] == [None, "alpine"]


async def test_the_refusal_of_the_cluster_reaches_the_assistant(synapse: FakeSynapse) -> None:
    reason = "the application ci runs commands only in a container: name an image"
    synapse.failures.append(httpx2.Response(403, text=reason))

    assert "name an image" in await refuse(serve(synapse, KEY), "jobs_run", command="make")


async def test_the_limits_of_a_key(synapse: FakeSynapse) -> None:
    rules = {"max_secs": 60, "containers_only": True}
    synapse.application = {"application": {"name": "ci", "rules": rules, "running": 0, "cpu_secs_today": 0}}

    assert (await call(serve(synapse, KEY), "cluster_get"))["application"]["rules"] == rules


async def test_applications_never_share_the_id_of_a_job(synapse: FakeSynapse) -> None:
    await call(serve(synapse), "jobs_wasm", module={"sha": "c" * 64}, request_key="one")
    await call(serve(synapse, KEY), "jobs_test", parts=1, request_key="one")

    assert synapse.tasks[0]["job_id"] != synapse.tasks[1]["job_id"]


async def test_the_first_request_of_a_key_finds_no_job(synapse: FakeSynapse) -> None:
    server = serve(synapse)
    synapse.failures.append(httpx2.Response(404, text="the application sent no such work"))

    assert (await call(server, "jobs_test", request_key="new"))["total"] == 1


async def test_jobs_of_one_application(server: MCPServer) -> None:
    assert (await call(server, "jobs_list", application="ci"))["query"]["application"] == "ci"
