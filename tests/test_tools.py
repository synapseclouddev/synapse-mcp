import base64
import json
from pathlib import Path
from typing import Any

import anyio
import httpx2
import pytest
from mcp import Client
from mcp.server import MCPServer
from mcp_types import TextContent

from synapse_mcp.cluster import Cluster
from tests.fake import LOG, NODE_KEY, TIMES, TOKEN, FakeSynapse
from tests.links import link

pytestmark = pytest.mark.anyio

RUNS = {
    "jobs_run",
    "jobs_test",
    "jobs_wasm",
    "workflows_run",
    "workflows_import",
    "jobs_cancel",
    "workflows_cancel",
    "jobs_free",
    "workflows_free",
}
DESTRUCTIVE = RUNS | {"nodes_revoke", "nodes_install"}
WRITES = DESTRUCTIVE | {"tasks_save", "jobs_save", "nodes_drain", "nodes_resume"}


async def call(server: MCPServer, tool: str, /, **arguments: Any) -> dict[str, Any]:
    async with Client(server) as client:
        result = await client.call_tool(tool, arguments)

    assert not result.is_error, result.content
    assert result.structured_content is None
    assert isinstance(result.content[0], TextContent)

    return dict(json.loads(result.content[0].text))


async def refuse(server: MCPServer, tool: str, /, **arguments: Any) -> str:
    async with Client(server) as client:
        result = await client.call_tool(tool, arguments)

    assert result.is_error
    assert isinstance(result.content[0], TextContent)

    return result.content[0].text


OBJECTS = {"cluster", "nodes", "jobs", "tasks", "workflows"}
ORDER = [
    "folder",
    "project",
    "repository",
    "ref",
    "artifacts",
    "return_patch",
    "cache",
    "placement",
    "image",
    "shell",
    "env",
    "timeout_secs",
    "wait_secs",
    "wait_for_node",
    "request_key",
]


async def test_names_and_parameters_follow_one_standard(server: MCPServer) -> None:
    async with Client(server) as client:
        tools = (await client.list_tools()).tools

    seen: dict[str, dict[str, Any]] = {}

    for tool in tools:
        name, _, action = tool.name.partition("_")
        fields = tool.input_schema.get("properties", {})
        common = [field for field in fields if field in ORDER]

        assert name in OBJECTS, tool.name
        assert action.isalpha(), tool.name
        assert common == [field for field in ORDER if field in fields], tool.name

        if "command" in fields or "stages" in fields or "module" in fields:
            assert list(fields)[-len(common) :] == common, tool.name

        for field, schema in fields.items():
            assert schema.get("description"), f"{tool.name} {field}"

            if field in ORDER and tool.name not in ("tasks_log", "workflows_import"):
                assert seen.setdefault(field, schema)["description"] == schema["description"]


async def test_annotations_tell_what_changes_machines(server: MCPServer) -> None:
    async with Client(server) as client:
        tools = (await client.list_tools()).tools

    hints = {tool.name: tool.annotations for tool in tools}

    assert len(hints) == 26
    assert {name for name, hint in hints.items() if hint and hint.destructive_hint} == DESTRUCTIVE
    assert {name for name, hint in hints.items() if hint and not hint.read_only_hint} == WRITES


async def test_installs_a_tool_of_the_catalog_only(server: MCPServer, synapse: FakeSynapse) -> None:
    answer = await call(server, "nodes_install", key=NODE_KEY, name="go")

    assert answer == {"key": NODE_KEY, "name": "go", "asked": True}
    assert synapse.installed == [(NODE_KEY, "go")]
    assert await refuse(server, "nodes_install", key=NODE_KEY, name="curl")


async def test_nodes_leave_out_the_series(server: MCPServer) -> None:
    answer = await call(server, "nodes_list")

    assert answer == {"nodes": [{"name": "desk", "state": "online", "shell": True}]}


async def test_runs_a_command(server: MCPServer, synapse: FakeSynapse) -> None:
    answer = await call(
        server,
        "jobs_run",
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
    await call(server, "jobs_run", command="ver", shell="cmd")

    assert (synapse.tasks[0]["shell"], synapse.tasks[0]["runs_on"]) == ("cmd", ["windows"])


async def test_a_run_that_goes_on_has_no_log(server: MCPServer, synapse: FakeSynapse) -> None:
    synapse.status = "running"
    answer = await call(server, "jobs_run", command="sleep 60", wait_secs=0)

    assert answer["finished"] is False
    assert "log" not in answer


async def test_spreads_wasm_inputs(server: MCPServer, synapse: FakeSynapse, root: Path) -> None:
    (root / "c.txt").write_text("three")

    answer = await call(
        server,
        "jobs_wasm",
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
    await call(server, "jobs_wasm", module={"sha": "c" * 64})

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
    if any(item.get("path") == "link" for item in inputs):
        link(root / "link", root.parent / "secret")

    await refuse(server, "jobs_wasm", module={"sha": "c" * 64}, inputs=inputs)

    assert synapse.requests == []


async def test_runs_and_cancels_a_workflow(server: MCPServer, synapse: FakeSynapse) -> None:
    stages = [
        {"name": "test", "command": "make", "shards": 2, "image": "node:22"},
        {"name": "end", "command": "echo", "needs": ["test"], "when": "always"},
    ]
    started = await call(server, "workflows_run", stages=stages)
    sent = synapse.workflows["wf-1"]["stages"]

    assert (started["id"], started["finished"]) == ("wf-1", False)
    assert (sent[0]["shards"], sent[0]["image"], sent[0]["wait_for_node"]) == (2, "node:22", False)
    assert (sent[1]["needs"], sent[1]["when"]) == (["test"], "always")

    cancelled = await call(server, "workflows_cancel", workflow_id="wf-1")

    assert (cancelled["status"], cancelled["finished"]) == ("cancelled", True)
    assert len((await call(server, "workflows_list"))["workflows"]) == 1


async def test_a_job_and_its_stages_are_timed(server: MCPServer, synapse: FakeSynapse) -> None:
    job = await call(server, "jobs_run", command="make")
    read = await call(server, "jobs_get", job_id=job["job_id"])
    module = await call(server, "jobs_wasm", module={"sha": "c" * 64})

    assert TIMES.items() <= read.items()
    assert TIMES.items() <= module.items()

    synapse.workflows["wf-9"] = {
        "id": "wf-9",
        "status": "running",
        "stages": [
            {"name": "a", "state": "done", "job_id": job["job_id"]},
            {"name": "b", "state": "waiting", "job_id": None},
            {"name": "c", "state": "done", "job_id": "gone"},
        ],
    }
    first, second, third = (await call(server, "workflows_get", workflow_id="wf-9"))["stages"]

    assert TIMES.items() <= first.items()
    assert not set(TIMES) & (set(second) | set(third))


async def test_a_job_is_answered_without_times(synapse: FakeSynapse) -> None:
    cluster = Cluster("http://synapse.test", TOKEN, transport=synapse.transport())
    synapse.failures = [httpx2.Response(500)]

    assert await cluster.times("job") == {}


@pytest.mark.parametrize(
    ("waiting", "expected"),
    [
        ({"nodes": []}, "a machine: none is connected"),
        (
            {"nodes": [{"node": "desk", "lacks": ["a free task slot", "a tool: cargo"]}]},
            "desk: a free task slot, a tool: cargo",
        ),
        (
            {"nodes": [{"node": "desk", "lacks": []}]},
            "desk: nothing: it takes the task when it next asks for work",
        ),
        ({"nodes": [], "held": "the application reached its limit"}, "the application reached its limit"),
    ],
)
async def test_a_pending_task_says_what_it_waits_for(
    server: MCPServer, synapse: FakeSynapse, waiting: dict[str, Any], expected: str
) -> None:
    synapse.status = "pending"
    synapse.waiting = waiting
    job = await call(server, "jobs_run", command="make")
    read = await call(server, "jobs_get", job_id=job["job_id"])

    assert [task["waits_for"] for task in read["tasks"]] == [expected]


async def test_a_task_that_started_waits_for_nothing(server: MCPServer, synapse: FakeSynapse) -> None:
    synapse.status = "pending"
    synapse.waiting = {"status": "running", "nodes": []}
    job = await call(server, "jobs_run", command="make")
    read = await call(server, "jobs_get", job_id=job["job_id"])

    assert "waits_for" not in read["tasks"][0]


async def test_reads_outputs(server: MCPServer) -> None:
    text = await call(server, "tasks_output", task_id=1, name="out.txt")
    binary = await call(server, "tasks_output", task_id=1, name="out.bin")

    assert (text["encoding"], text["content"]) == ("text", "done")
    assert (binary["encoding"], binary["content"]) == ("base64", "/wA=")
    assert "larger than 2 bytes" in await refuse(
        server, "tasks_output", task_id=1, name="out.txt", max_bytes=2
    )


async def test_a_default_read_of_an_output_stops_at_32_kib(server: MCPServer, synapse: FakeSynapse) -> None:
    synapse.outputs["big.txt"] = b"a" * (32 << 10) + b"b"

    assert "larger than 32768 bytes" in await refuse(server, "tasks_output", task_id=1, name="big.txt")

    whole = await call(server, "tasks_output", task_id=1, name="big.txt", max_bytes=1 << 20)

    assert whole["size"] == (32 << 10) + 1


async def test_a_missing_output_names_the_ones_there_are(server: MCPServer, synapse: FakeSynapse) -> None:
    message = await refuse(server, "tasks_output", task_id=1, name="none.txt")

    assert "404" in message
    assert "Task 1 has: out.bin, out.txt" in message

    synapse.outputs.clear()

    assert "Task 1 has: no outputs" in await refuse(server, "tasks_output", task_id=1, name="out.txt")


async def test_saves_an_output_once(server: MCPServer, root: Path) -> None:
    arguments: dict[str, Any] = {"task_id": 1, "name": "out.bin", "path": "new/out.bin"}

    await call(server, "tasks_save", **arguments)

    assert (root / "new/out.bin").read_bytes() == b"\xff\x00"
    assert "already exists" in await refuse(server, "tasks_save", **arguments)
    assert "outside" in await refuse(server, "tasks_save", task_id=1, name="out.bin", path="../x")


async def test_reads_history_and_tasks(server: MCPServer) -> None:
    jobs = await call(server, "jobs_list", status="failed", limit=5)
    log = await call(server, "tasks_log", job_id="mcp-1", task_id=1, before=9)

    assert jobs["query"] == {"status": "failed", "limit": "5"}
    assert log["text"] == LOG
    assert (await call(server, "tasks_get", task_id=3))["task_id"] == 3


async def test_names_stay_inside_their_segment(server: MCPServer, synapse: FakeSynapse) -> None:
    await refuse(server, "workflows_get", workflow_id="../nodes?x=1")
    await refuse(server, "workflows_get", workflow_id="..")

    assert [request.url.raw_path for request in synapse.requests] == [b"/v1/workflows/..%2Fnodes%3Fx%3D1"]


async def test_unknown_job_is_an_error(server: MCPServer) -> None:
    assert "no such job" in await refuse(server, "jobs_get", job_id="nope")


async def test_errors_hide_the_token(server: MCPServer, synapse: FakeSynapse) -> None:
    synapse.failures = [httpx2.Response(422, text=f"bad {TOKEN}")]
    message = await refuse(server, "workflows_list")

    assert "server answered 422: bad [token]" in message

    synapse.failures = [httpx2.Response(422, text="x" * 480 + TOKEN)]

    assert "syn_admin_" not in await refuse(server, "workflows_list")


async def test_redirects_are_not_followed(server: MCPServer, synapse: FakeSynapse) -> None:
    synapse.failures = [httpx2.Response(302, headers={"Location": "http://elsewhere.test"})]

    assert "redirects are not followed" in await refuse(server, "nodes_list")
    assert len(synapse.requests) == 1


async def test_only_reads_are_repeated(
    server: MCPServer, synapse: FakeSynapse, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def skip(_: float) -> None:
        return None

    monkeypatch.setattr("synapse_mcp.client.anyio.sleep", skip)

    synapse.failures = [httpx2.ReadError("lost"), httpx2.Response(503)]
    await call(server, "nodes_list")

    assert len(synapse.requests) == 3

    synapse.failures = [httpx2.ReadError("lost")]

    assert "cannot reach" in await refuse(server, "jobs_run", command="deploy")
    assert len(synapse.requests) == 4


async def test_a_refused_token_tells_why(server: MCPServer, synapse: FakeSynapse) -> None:
    synapse.failures = [httpx2.Response(401, text="this server has no cluster with this token")]

    assert "no cluster with this token" in await refuse(server, "nodes_list")

    synapse.failures = [httpx2.Response(401)]

    assert "the token is wrong" in await refuse(server, "nodes_list")


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("jobs_run", {"command": "  "}),
        ("jobs_run", {"command": "dir", "image": "alpine", "shell": "cmd"}),
        ("workflows_run", {"stages": [{"name": "unit tests", "command": "true"}]}),
        ("workflows_run", {"stages": [{"name": "a" * 101, "command": "true"}]}),
    ],
)
async def test_refuses_what_the_server_would_not_run(
    server: MCPServer, synapse: FakeSynapse, tool: str, arguments: dict[str, Any]
) -> None:
    await refuse(server, tool, **arguments)

    assert not synapse.requests


async def test_a_result_is_sent_once(server: MCPServer) -> None:
    async with Client(server) as client:
        tools = (await client.list_tools()).tools

    assert [tool.name for tool in tools if tool.output_schema] == []


async def test_saves_the_files_of_a_job_a_few_at_a_time(
    server: MCPServer, synapse: FakeSynapse, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    active = 0
    most = 0
    read = Cluster.output

    async def slow(cluster: Cluster, task_id: int, name: str) -> bytes:
        nonlocal active, most
        active += 1
        most = max(most, active)
        await anyio.sleep(0.01)
        active -= 1

        return await read(cluster, task_id, name)

    monkeypatch.setattr(Cluster, "output", slow)
    synapse.outputs = {f"{number}.txt": str(number).encode() for number in range(10)}
    job = await call(server, "jobs_run", command="make")

    saved = await call(server, "jobs_save", job_id=job["job_id"], path="all")

    assert most == 4
    assert [Path(file).name for file in saved["files"]] == list(synapse.outputs)
    assert (root / "all/9.txt").read_bytes() == b"9"
    assert "already exists" in await refuse(server, "jobs_save", job_id=job["job_id"], path="all")


async def test_machines_show_the_latest_install_of_each_tool(server: MCPServer, synapse: FakeSynapse) -> None:
    def install(tool: str, state: str, at: int) -> dict[str, Any]:
        return {"tool": tool, "state": state, "requested_ms": at, "requested_by": "owner@example.com, from x"}

    synapse.node = {
        "tools": [{"name": "go"}],
        "installs": [
            install("node", "failed", 1),
            install("go", "failed", 2),
            install("node", "succeeded", 3),
            install("ruby", "failed", 4),
        ],
    }

    node = (await call(server, "nodes_list"))["nodes"][0]

    assert [(one["tool"], one["state"]) for one in node["installs"]] == [
        ("node", "succeeded"),
        ("ruby", "failed"),
    ]
    assert "owner@example.com" not in str(node)


async def test_disk_is_asked_only_when_it_is_set(server: MCPServer, synapse: FakeSynapse) -> None:
    await call(server, "jobs_run", command="make")
    await call(server, "jobs_run", command="make", placement={"disk_mb": 2048})
    await call(
        server,
        "workflows_run",
        stages=[{"name": "build", "command": "make", "disk_mb": 512}, {"name": "report", "command": "ls"}],
    )

    stages = synapse.workflows["wf-1"]["stages"]

    assert "disk_mb" not in synapse.tasks[0]
    assert synapse.tasks[1]["disk_mb"] == 2048
    assert stages[0]["disk_mb"] == 512
    assert "disk_mb" not in stages[1]


async def test_the_storage_left_is_passed_on(server: MCPServer, synapse: FakeSynapse) -> None:
    stages = [{"name": "build", "command": "make"}]

    assert "storage_left_bytes" not in await call(server, "jobs_run", command="make")

    synapse.storage_left = 0
    job = await call(server, "jobs_run", command="make")
    tests = await call(server, "jobs_test", parts=2)
    wasm = await call(server, "jobs_wasm", module={"sha": "b" * 64})
    workflow = await call(server, "workflows_run", stages=stages)

    assert [work["storage_left_bytes"] for work in (job, tests, wasm, workflow)] == [0, 0, 0, 0]


async def test_the_files_of_finished_work_are_deleted(server: MCPServer, synapse: FakeSynapse) -> None:
    job = await call(server, "jobs_run", command="make")
    await call(server, "workflows_run", stages=[{"name": "build", "command": "make"}])

    freed = await call(server, "jobs_free", job_id=job["job_id"])
    other = await call(server, "workflows_free", workflow_id="wf-1")

    assert freed == {"job_id": job["job_id"], "freed_bytes": 64}
    assert other == {"workflow_id": "wf-1", "freed_bytes": 64}
    assert synapse.freed == [job["job_id"], "wf-1"]


async def test_work_that_has_not_ended_keeps_its_files(server: MCPServer, synapse: FakeSynapse) -> None:
    synapse.status = "running"
    job = await call(server, "jobs_run", command="make")

    assert "has not ended" in await refuse(server, "jobs_free", job_id=job["job_id"])


async def test_a_server_that_cannot_delete_files_is_named(server: MCPServer, synapse: FakeSynapse) -> None:
    synapse.frees = False
    job = await call(server, "jobs_run", command="make")
    await call(server, "workflows_run", stages=[{"name": "build", "command": "make"}])

    assert "update it" in await refuse(server, "jobs_free", job_id=job["job_id"])
    assert "update it" in await refuse(server, "workflows_free", workflow_id="wf-1")
    assert "not found" in await refuse(server, "workflows_free", workflow_id="wf-9")
