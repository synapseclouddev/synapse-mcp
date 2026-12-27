import base64
from pathlib import Path
from typing import Any

import httpx2
import pytest
from mcp import Client
from mcp.server import MCPServer
from mcp_types import TextContent

from tests.fake import LOG, TOKEN, FakeSynapse

pytestmark = pytest.mark.anyio

RUNS = {"run_command", "run_tests", "run_wasm", "run_workflow", "cancel_job", "cancel_workflow"}
DESTRUCTIVE = RUNS | {"revoke_node"}
WRITES = DESTRUCTIVE | {"save_task_output", "save_job_outputs", "drain_node", "resume_node"}


async def call(server: MCPServer, tool: str, /, **arguments: Any) -> dict[str, Any]:
    async with Client(server) as client:
        result = await client.call_tool(tool, arguments)

    assert not result.is_error, result.content
    assert isinstance(result.structured_content, dict)

    return result.structured_content


async def refuse(server: MCPServer, tool: str, /, **arguments: Any) -> str:
    async with Client(server) as client:
        result = await client.call_tool(tool, arguments)

    assert result.is_error
    assert isinstance(result.content[0], TextContent)

    return result.content[0].text


async def test_annotations_tell_what_changes_machines(server: MCPServer) -> None:
    async with Client(server) as client:
        tools = (await client.list_tools()).tools

    hints = {tool.name: tool.annotations for tool in tools}

    assert len(hints) == 22
    assert {name for name, hint in hints.items() if hint and hint.destructive_hint} == DESTRUCTIVE
    assert {name for name, hint in hints.items() if hint and not hint.read_only_hint} == WRITES


async def test_nodes_leave_out_the_series(server: MCPServer) -> None:
    answer = await call(server, "list_nodes")

    assert answer == {"nodes": [{"name": "desk", "state": "online", "shell": True}]}


async def test_runs_a_command(server: MCPServer, synapse: FakeSynapse) -> None:
    answer = await call(
        server,
        "run_command",
        command="echo hello",
        image="alpine",
        env={"A": "b"},
        placement={"runs_on": ["linux"], "memory_mb": 64, "cpus": 0.5, "retries": 1},
    )
    task = synapse.tasks[0]

    assert answer["finished"] is True
    assert answer["log"]["text"] == LOG
    assert synapse.ready == [1]
    assert task["command"] == "echo hello"
    assert task["runs_on"] == ["docker", "linux"]
    assert task["limits"] == {"memory_mb": 64, "fuel": 0, "timeout_secs": 3600}
    assert (task["cpu_millis"], task["retries"], task["env"]) == (500, 1, {"A": "b"})


async def test_cmd_goes_to_windows(server: MCPServer, synapse: FakeSynapse) -> None:
    await call(server, "run_command", command="ver", shell="cmd")

    assert (synapse.tasks[0]["shell"], synapse.tasks[0]["runs_on"]) == ("cmd", ["windows"])


async def test_a_run_that_goes_on_has_no_log(server: MCPServer, synapse: FakeSynapse) -> None:
    synapse.status = "running"
    answer = await call(server, "run_command", command="sleep 60", wait_secs=0)

    assert answer["finished"] is False
    assert "log" not in answer


async def test_spreads_wasm_inputs(server: MCPServer, synapse: FakeSynapse, root: Path) -> None:
    (root / "c.txt").write_text("three")

    answer = await call(
        server,
        "run_wasm",
        module={"base64": base64.b64encode(b"\0asm").decode()},
        inputs=[
            {"name": "a.txt", "text": "one"},
            {"name": "b.txt", "base64": "dHdv"},
            {"name": "c.txt", "path": "c.txt"},
        ],
        batch_size=2,
    )

    assert answer["total"] == 2
    assert answer["module_sha"] == "b" * 64
    assert [task["input_names"] for task in synapse.tasks] == [["a.txt", "b.txt"], ["c.txt"]]
    assert synapse.tasks[0]["args"] == ["task", "/in", "/out"]
    assert synapse.tasks[0]["limits"]["memory_mb"] == 512
    assert synapse.inputs == {(1, "a.txt"): b"one", (1, "b.txt"): b"two", (2, "c.txt"): b"three"}


async def test_reuses_a_module(server: MCPServer, synapse: FakeSynapse) -> None:
    await call(server, "run_wasm", module={"sha": "c" * 64})

    assert synapse.tasks[0]["module_sha"] == "c" * 64
    assert all(request.url.path != "/v1/modules" for request in synapse.requests)


@pytest.mark.parametrize(
    "inputs",
    [
        [{"name": "a", "text": "1"}, {"name": "a", "text": "2"}],
        [{"name": "a"}],
        [{"name": "a", "text": "1", "base64": "MQ=="}],
        [{"name": "a", "base64": "?"}],
        [{"name": "../a", "text": "1"}],
        [{"name": "a", "path": "../secret"}],
        [{"name": "a", "path": "/etc/hosts"}],
        [{"name": "a", "path": "link"}],
    ],
)
async def test_bad_inputs_send_nothing(
    server: MCPServer, synapse: FakeSynapse, root: Path, inputs: list[dict[str, str]]
) -> None:
    (root.parent / "secret").write_text("secret")
    (root / "link").symlink_to(root.parent / "secret")

    await refuse(server, "run_wasm", module={"sha": "c" * 64}, inputs=inputs)

    assert synapse.requests == []


async def test_runs_and_cancels_a_workflow(server: MCPServer, synapse: FakeSynapse) -> None:
    stages = [
        {"name": "test", "command": "make", "shards": 2, "image": "node:22"},
        {"name": "end", "command": "echo", "needs": ["test"], "when": "always"},
    ]
    started = await call(server, "run_workflow", stages=stages)
    sent = synapse.workflows["wf-1"]["stages"]

    assert (started["id"], started["finished"]) == ("wf-1", False)
    assert (sent[0]["shards"], sent[0]["image"], sent[0]["wait_for_node"]) == (2, "node:22", False)
    assert (sent[1]["needs"], sent[1]["when"]) == (["test"], "always")

    cancelled = await call(server, "cancel_workflow", workflow_id="wf-1")

    assert (cancelled["status"], cancelled["finished"]) == ("cancelled", True)
    assert len((await call(server, "list_workflows"))["workflows"]) == 1


async def test_reads_outputs(server: MCPServer) -> None:
    text = await call(server, "get_task_output", task_id=1, name="out.txt")
    binary = await call(server, "get_task_output", task_id=1, name="out.bin")

    assert (text["encoding"], text["content"]) == ("text", "done")
    assert (binary["encoding"], binary["content"]) == ("base64", "/wA=")
    assert "larger than 2 bytes" in await refuse(
        server, "get_task_output", task_id=1, name="out.txt", max_bytes=2
    )


async def test_a_missing_output_names_the_ones_there_are(server: MCPServer, synapse: FakeSynapse) -> None:
    message = await refuse(server, "get_task_output", task_id=1, name="none.txt")

    assert "404" in message
    assert "Task 1 has: out.bin, out.txt" in message

    synapse.outputs.clear()

    assert "Task 1 has: no outputs" in await refuse(server, "get_task_output", task_id=1, name="out.txt")


async def test_saves_an_output_once(server: MCPServer, root: Path) -> None:
    arguments: dict[str, Any] = {"task_id": 1, "name": "out.bin", "path": "new/out.bin"}

    await call(server, "save_task_output", **arguments)

    assert (root / "new/out.bin").read_bytes() == b"\xff\x00"
    assert "already exists" in await refuse(server, "save_task_output", **arguments)
    assert "outside" in await refuse(server, "save_task_output", task_id=1, name="out.bin", path="../x")


async def test_reads_history_and_tasks(server: MCPServer) -> None:
    jobs = await call(server, "list_jobs", status="failed", limit=5)
    log = await call(server, "get_task_log", job_id="mcp-1", task_id=1, before=9)

    assert jobs["query"] == {"status": "failed", "limit": "5"}
    assert log["text"] == LOG
    assert (await call(server, "get_task", task_id=3))["task_id"] == 3


async def test_names_stay_inside_their_segment(server: MCPServer, synapse: FakeSynapse) -> None:
    await refuse(server, "get_workflow", workflow_id="../nodes?x=1")
    await refuse(server, "get_workflow", workflow_id="..")

    assert [request.url.raw_path for request in synapse.requests] == [b"/v1/workflows/..%2Fnodes%3Fx%3D1"]


async def test_unknown_job_is_an_error(server: MCPServer) -> None:
    assert "no such job" in await refuse(server, "get_job", job_id="nope")


async def test_errors_hide_the_token(server: MCPServer, synapse: FakeSynapse) -> None:
    synapse.failures = [httpx2.Response(422, text=f"bad {TOKEN}")]
    message = await refuse(server, "list_workflows")

    assert "server answered 422: bad [token]" in message

    synapse.failures = [httpx2.Response(422, text="x" * 480 + TOKEN)]

    assert "syn_admin_" not in await refuse(server, "list_workflows")


async def test_redirects_are_not_followed(server: MCPServer, synapse: FakeSynapse) -> None:
    synapse.failures = [httpx2.Response(302, headers={"Location": "http://elsewhere.test"})]

    assert "redirects are not followed" in await refuse(server, "list_nodes")
    assert len(synapse.requests) == 1


async def test_only_reads_are_repeated(
    server: MCPServer, synapse: FakeSynapse, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def skip(_: float) -> None:
        return None

    monkeypatch.setattr("synapse_mcp.client.anyio.sleep", skip)

    synapse.failures = [httpx2.ReadError("lost"), httpx2.Response(503)]
    await call(server, "list_nodes")

    assert len(synapse.requests) == 3

    synapse.failures = [httpx2.ReadError("lost")]

    assert "cannot reach" in await refuse(server, "run_command", command="deploy")
    assert len(synapse.requests) == 4


async def test_a_refused_token_tells_why(server: MCPServer, synapse: FakeSynapse) -> None:
    synapse.failures = [httpx2.Response(401, text="this server has no cluster with this token")]

    assert "no cluster with this token" in await refuse(server, "list_nodes")

    synapse.failures = [httpx2.Response(401)]

    assert "the token is wrong" in await refuse(server, "list_nodes")


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("run_command", {"command": "  "}),
        ("run_command", {"command": "dir", "image": "alpine", "shell": "cmd"}),
        ("run_workflow", {"stages": [{"name": "unit tests", "command": "true"}]}),
        ("run_workflow", {"stages": [{"name": "a" * 101, "command": "true"}]}),
    ],
)
async def test_refuses_what_the_server_would_not_run(
    server: MCPServer, synapse: FakeSynapse, tool: str, arguments: dict[str, Any]
) -> None:
    await refuse(server, tool, **arguments)

    assert not synapse.requests
