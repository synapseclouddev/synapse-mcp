from pathlib import Path
from typing import Any

import httpx2
import pytest
from mcp.server import MCPServer

from tests.fake import FakeSynapse
from tests.test_tools import call, refuse

pytestmark = pytest.mark.anyio

STAGES = [
    {"name": "build", "command": "make secret-step", "needs": [], "cpu_millis": 500},
    {"name": "test", "command": "make test", "needs": ["build"]},
]


def translation(**changes: Any) -> dict[str, Any]:
    return {
        "format": "github",
        "stages": STAGES,
        "notes": [{"level": "gap", "message": "no cache"}, {"level": "change", "message": "one shell"}],
        "parameters": [],
        "sources": ["actions/checkout@v4"],
        "checkout": True,
        "problem": None,
        **changes,
    }


async def test_previews_without_running(server: MCPServer, synapse: FakeSynapse) -> None:
    synapse.translation = translation()
    answer = await call(
        server,
        "workflows_import",
        pipeline={"text": "on: push"},
        repository="a/b",
        ref="main",
        inputs={"x": "1"},
    )

    assert answer == {
        "started": False,
        "format": "github",
        "stages": [{"name": "build", "needs": []}, {"name": "test", "needs": ["build"]}],
        "gaps": ["no cache"],
        "changes": ["one shell"],
        "sources": ["actions/checkout@v4"],
        "parameters": [],
        "checkout": True,
    }
    assert synapse.translated == [
        {"text": "on: push", "repository": "a/b", "ref": "main", "inputs": {"x": "1"}}
    ]
    assert synapse.workflows == {}


async def test_nothing_to_warn_still_waits_for_approval(server: MCPServer, synapse: FakeSynapse) -> None:
    synapse.translation = translation(format="synapse", notes=[], sources=[])

    assert (await call(server, "workflows_import", pipeline={"text": "jobs:"}))["started"] is False
    assert synapse.workflows == {}


async def test_runs_the_stages_as_translated(server: MCPServer, synapse: FakeSynapse, root: Path) -> None:
    synapse.translation = translation()
    (root / "ci.yml").write_text("on: push")

    answer = await call(
        server, "workflows_import", pipeline={"path": "ci.yml"}, approved=True, request_key="nightly"
    )
    sent = synapse.workflows["wf-1"]

    assert (answer["id"], answer["finished"]) == ("wf-1", False)
    assert (answer["gaps"], answer["sources"]) == (["no cache"], ["actions/checkout@v4"])
    assert (sent["stages"], sent["request_key"]) == (STAGES, "nightly")
    assert synapse.translated == [{"text": "on: push"}]


async def test_queues_every_stage_for_a_machine(server: MCPServer, synapse: FakeSynapse) -> None:
    synapse.translation = translation()

    await call(server, "workflows_import", pipeline={"text": "x"}, approved=True, wait_for_node=True)

    assert all(stage["wait_for_node"] is True for stage in synapse.workflows["wf-1"]["stages"])


@pytest.mark.parametrize(
    ("problem", "message"),
    [
        ({"message": "bad key", "line": 3, "column": 5}, "at line 3, column 5: bad key"),
        ({"message": "bad key", "line": 3, "column": None}, "at line 3: bad key"),
        ({"message": "bad key"}, "cannot be imported: bad key"),
    ],
)
async def test_a_problem_runs_nothing(
    server: MCPServer, synapse: FakeSynapse, problem: dict[str, Any], message: str
) -> None:
    synapse.translation = translation(stages=[], problem=problem)

    assert message in await refuse(server, "workflows_import", pipeline={"text": "x"}, approved=True)
    assert synapse.workflows == {}


@pytest.mark.parametrize("status", [404, 405])
async def test_an_old_server_must_be_updated(server: MCPServer, synapse: FakeSynapse, status: int) -> None:
    synapse.failures = [httpx2.Response(status)]

    assert "update the server" in await refuse(server, "workflows_import", pipeline={"text": "x"})


async def test_reads_only_allowed_files(server: MCPServer, synapse: FakeSynapse, root: Path) -> None:
    (root.parent / "secret").write_text("secret")

    assert "outside" in await refuse(server, "workflows_import", pipeline={"path": "../secret"})
    assert synapse.requests == []
