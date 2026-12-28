from types import SimpleNamespace
from typing import Any

import httpx2
import pytest
from mcp import Client
from mcp.server import MCPServer

from synapse_mcp.cluster import Cluster
from tests.fake import LOG, TOKEN, FakeSynapse
from tests.test_tools import call, refuse

pytestmark = pytest.mark.anyio


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("synapse_mcp.cluster.POLL_SECS", 0.01)


def logs(synapse: FakeSynapse) -> list[dict[str, str]]:
    return [dict(request.url.params) for request in synapse.requests if request.url.path.endswith("/log")]


async def test_the_same_key_runs_once(server: MCPServer, synapse: FakeSynapse) -> None:
    first = await call(server, "jobs_run", command="make", request_key="build 1")
    again = await call(server, "jobs_run", command="make", request_key="build 1")
    other = await call(server, "jobs_run", command="make", request_key="build 2")

    assert first["job_id"] == again["job_id"] != other["job_id"]
    assert ("repeated" in first, again["repeated"]) == (False, True)
    assert len(synapse.tasks) == 2
    assert "something else" in await refuse(server, "jobs_run", command="ls", request_key="build 1")


async def test_a_lost_answer_does_not_run_twice(server: MCPServer, synapse: FakeSynapse) -> None:
    arguments: dict[str, Any] = {"command": "make", "request_key": "build"}
    await call(server, "jobs_run", **arguments)
    synapse.ready.clear()
    await call(server, "jobs_run", **arguments)

    assert (len(synapse.tasks), synapse.ready) == (1, [1])


async def test_every_batch_has_its_own_key(server: MCPServer, synapse: FakeSynapse) -> None:
    arguments: dict[str, Any] = {
        "module": {"sha": "c" * 64},
        "inputs": [{"name": "a", "text": "1"}, {"name": "b", "text": "2"}],
        "batch_size": 1,
        "request_key": "resize",
    }
    first = await call(server, "jobs_wasm", **arguments)
    again = await call(server, "jobs_wasm", **arguments)

    assert [task["request_key"] for task in synapse.tasks] == ["resize/0", "resize/1"]
    assert (first["total"], again["total"], again["repeated"]) == (2, 2, True)


async def test_a_workflow_carries_the_key(server: MCPServer, synapse: FakeSynapse) -> None:
    await call(server, "workflows_run", stages=[{"name": "a", "command": "make"}], request_key="nightly")
    await call(server, "workflows_run", stages=[{"name": "a", "command": "make"}])

    assert synapse.workflows["wf-1"]["request_key"] == "nightly"
    assert "request_key" not in synapse.workflows["wf-2"]


async def test_a_log_is_read_from_a_position(server: MCPServer, synapse: FakeSynapse) -> None:
    await call(server, "tasks_log", job_id="j", task_id=1, start=6, wait_secs=5, max_bytes=100)
    await call(server, "tasks_log", job_id="j", task_id=1, errors_only=True, max_bytes=100)

    assert logs(synapse) == [{"bytes": "100", "from": "6", "wait": "5"}, {"bytes": "100", "errors": "true"}]

    await refuse(server, "tasks_log", job_id="j", task_id=1, start=6, before=9)
    await refuse(server, "tasks_log", job_id="j", task_id=1, start=6, errors_only=True)


async def test_a_failure_brings_its_errors(server: MCPServer, synapse: FakeSynapse) -> None:
    synapse.status = "failed"
    run = await call(server, "jobs_run", command="make")
    job = await call(server, "jobs_get", job_id=run["job_id"])

    assert run["log"]["text"] == LOG
    assert job["errors"] == [{"task_id": 1, "text": LOG}]
    assert [log["errors"] for log in logs(synapse)] == ["true", "true"]

    synapse.status = "done"

    assert "errors" not in await call(server, "jobs_get", job_id=run["job_id"])


async def test_the_wait_tells_its_progress(server: MCPServer, synapse: FakeSynapse) -> None:
    synapse.status = "running"
    seen: list[tuple[float, float | None, str | None]] = []

    async def report(progress: float, total: float | None, message: str | None) -> None:
        seen.append((progress, total, message))
        synapse.status = "done"

    async with Client(server) as client:
        await client.call_tool("jobs_run", {"command": "make", "wait_secs": 30}, progress_callback=report)

    assert seen == [(0, 1, "1 running, 0 failed")]


async def test_a_lost_upload_is_sent_again(
    server: MCPServer, synapse: FakeSynapse, monkeypatch: pytest.MonkeyPatch, root: Any
) -> None:
    async def skip(_: float) -> None:
        return None

    (root / "a.txt").write_text("a")
    monkeypatch.setattr("synapse_mcp.client.anyio.sleep", skip)
    synapse.failures = [httpx2.Response(200, json={}), httpx2.ReadError("lost")]

    await call(server, "jobs_run", command="make", folder=".")

    assert len(synapse.tasks) == 1


async def test_a_running_task_says_where_it_is_and_what_it_prints(
    server: MCPServer, synapse: FakeSynapse
) -> None:
    job = await call(server, "jobs_run", command="make")
    synapse.status = "running"

    task = (await call(server, "jobs_get", job_id=job["job_id"]))["tasks"][0]

    assert (task["agent"], task["log_tail"]) == ("desk", LOG)
    assert task["elapsed_ms"] > 0


async def test_waiting_reads_less_and_less(
    server: MCPServer, synapse: FakeSynapse, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [0.0]
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)
        clock[0] += seconds

    await call(server, "jobs_run", command="make")
    synapse.status = "running"
    monkeypatch.setattr("synapse_mcp.cluster.POLL_SECS", 1.0)
    monkeypatch.setattr("synapse_mcp.cluster.time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr("synapse_mcp.cluster.anyio", SimpleNamespace(sleep=sleep))

    cluster = Cluster("http://synapse.test", TOKEN, transport=synapse.transport())
    job = await cluster.job(synapse.tasks[0]["job_id"], wait=20)

    assert not job["finished"]
    assert slept == [1.0, 1.5, 2.25, 3.375, 5.0, 5.0, 1.875]
