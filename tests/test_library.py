import subprocess
import sys

import pytest

from synapse_mcp import Cluster, ConfigError, Placement, ServerError, Stage, SynapseError
from tests.fake import LOG, SESSION, TOKEN, FakeSynapse

pytestmark = pytest.mark.anyio

URL = "http://synapse.test"


def cluster(synapse: FakeSynapse) -> Cluster:
    return Cluster(URL, TOKEN, transport=synapse.transport())


async def test_runs_a_command_and_reads_its_log(synapse: FakeSynapse) -> None:
    async with cluster(synapse) as it:
        job = await it.run("echo hello", placement=Placement(runs_on=["linux"]), wait=5)

    assert job["finished"]
    assert job["log"]["text"] == LOG
    assert synapse.tasks[0]["runs_on"] == ["linux"]


async def test_submits_a_module_with_its_inputs(synapse: FakeSynapse) -> None:
    async with cluster(synapse) as it:
        job = await it.submit(b"wasm", {"a": b"1", "b": b"2"}, batch_size=1)
        again = await it.submit(job["module_sha"])
        output = await it.output(1, "out.bin")

    assert (job["total"], again["total"]) == (2, 1)
    assert synapse.inputs == {(1, "a"): b"1", (2, "b"): b"2"}
    assert output == b"\xff\x00"


async def test_follows_a_workflow(synapse: FakeSynapse) -> None:
    async with cluster(synapse) as it:
        workflow = await it.run_workflow([Stage(name="a", command="true"), {"name": "b", "command": "true"}])
        cancelled = await it.cancel_workflow(workflow["id"])

        assert [item["id"] for item in await it.workflows()] == [workflow["id"]]

    assert cancelled["status"] == "cancelled"


async def test_lists_and_reads(synapse: FakeSynapse) -> None:
    async with cluster(synapse) as it:
        assert (await it.nodes())[0]["name"] == "desk"
        assert (await it.info())["nodes"] == 1
        assert (await it.task(1))["task_id"] == 1
        assert (await it.jobs(status="done"))["items"] == []


async def test_signs_in_and_out(synapse: FakeSynapse) -> None:
    async with await Cluster.login("a@b.co", "a long password", URL, transport=synapse.transport()) as it:
        await it.logout()

    assert synapse.requests[-1].headers["authorization"] == f"Bearer {SESSION}"


async def test_raises_its_own_errors(synapse: FakeSynapse) -> None:
    async with cluster(synapse) as it:
        with pytest.raises(SynapseError, match="no such job"):
            await it.job("nope")

        with pytest.raises(ServerError) as error:
            await it.workflow("nope")

    assert error.value.status == 404


def test_refuses_a_join_token() -> None:
    with pytest.raises(ConfigError):
        Cluster(URL, "syn_join_" + "a" * 64)


def test_importing_starts_no_server() -> None:
    code = "import sys, synapse_mcp; assert not any(m == 'mcp' or m.startswith('mcp.') for m in sys.modules)"

    subprocess.run([sys.executable, "-c", code], check=True)
