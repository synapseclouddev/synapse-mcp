import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from mcp.server import MCPServer

from synapse_mcp.errors import SynapseError
from synapse_mcp.testing import JEST, JUNIT, merge, read_report, suite
from tests.fake import FakeSynapse
from tests.test_tools import call, refuse

PASSING = "def test_ok():\n    assert True\n"
FAILING = "def test_bad():\n    assert 1 == 2\n"
XML = b"""<?xml version="1.0"?><testsuites><testsuite>
<testcase classname="a" name="one" time="0.5"/>
<testcase classname="a" name="two" time="1"><failure message="m">boom</failure></testcase>
<testcase classname="a" name="three"><error message="broke"/></testcase>
<testcase classname="a" name="four"><skipped/></testcase>
</testsuite></testsuites>"""


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def part(folder: Path, line: str, shard: int, shards: int) -> int:
    variables = {**os.environ, "SYNAPSE_SHARD": str(shard), "SYNAPSE_SHARDS": str(shards)}

    return subprocess.run(["/bin/sh", "-c", line], cwd=folder, env=variables, capture_output=True).returncode


@pytest.mark.skipif(os.name == "nt", reason="needs a POSIX shell")
def test_every_test_runs_in_exactly_one_part(tmp_path: Path) -> None:
    (tmp_path / "pkg sub").mkdir()
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "test_a.py").write_text(PASSING)
    (tmp_path / "pkg sub" / "b_test.py").write_text(FAILING)
    (tmp_path / "pkg sub" / "test_c.py").write_text(PASSING)
    (tmp_path / "test_empty.py").write_text("")
    (tmp_path / "node_modules" / "test_no.py").write_text(FAILING)

    line = suite("pytest", f"'{sys.executable}' -m pytest -p no:cacheprovider", "echo ready", ()).command
    codes, reports = [], []

    for shard in range(1, 6):
        report = tmp_path / JUNIT
        report.unlink(missing_ok=True)
        codes.append(part(tmp_path, line, shard, 5))

        if report.exists():
            reports.append((shard, read_report(JUNIT, report.read_bytes())))

    results = merge(reports, 10)

    assert sorted(codes) == [0, 0, 0, 0, 1]
    assert (results["tests"], results["passed"], results["failed"]) == (3, 2, 1)
    assert "test_bad" in results["failures"][0]["name"]


@pytest.mark.skipif(os.name == "nt", reason="needs a POSIX shell")
def test_a_failed_setup_fails_the_part(tmp_path: Path) -> None:
    (tmp_path / "test_a.py").write_text(PASSING)

    assert part(tmp_path, suite("pytest", None, "false", ()).command, 1, 1) != 0


def test_reports_are_read_and_joined() -> None:
    jest = {
        "testResults": [
            {
                "name": "a.js",
                "status": "failed",
                "startTime": 1000,
                "endTime": 3000,
                "assertionResults": [
                    {"status": "passed", "fullName": "a"},
                    {"status": "failed", "fullName": "b", "failureMessages": ["x" * 5000]},
                    {"status": "pending", "fullName": "c"},
                ],
            },
            {"name": "b.js", "status": "failed", "message": "syntax", "assertionResults": []},
        ]
    }
    first = read_report(JUNIT, XML)
    second = read_report(JEST, json.dumps(jest).encode())
    results = merge([(1, first), (2, second)], 3)

    assert (first["tests"], first["passed"], first["failed"], first["skipped"]) == (4, 1, 2, 1)
    assert [failure["message"] for failure in first["failures"]] == ["boom", "broke"]
    assert (second["passed"], second["failed"], second["skipped"], second["seconds"]) == (1, 2, 1, 2.0)
    assert (results["tests"], results["failed"], results["seconds"]) == (8, 4, 3.5)
    assert (len(results["failures"]), results["failures_total"]) == (3, 4)
    assert results["failures"][2]["task_id"] == 2
    assert len(results["failures"][2]["message"]) < 2000


@pytest.mark.parametrize(
    ("name", "content"),
    [
        (JUNIT, b"not xml"),
        (JUNIT, b'<!DOCTYPE a [<!ENTITY b "c">]><testsuite><testcase name="&b;"/></testsuite>'),
        (JEST, b"[]"),
        (JEST, b"{}"),
    ],
)
def test_a_bad_report_is_refused(name: str, content: bytes) -> None:
    with pytest.raises(SynapseError, match="not a test report"):
        read_report(name, content)


def test_a_suite_is_checked() -> None:
    with pytest.raises(SynapseError):
        suite("custom", None, None, ())

    with pytest.raises(SynapseError):
        suite("jest", None, None, ["a"])

    with pytest.raises(SynapseError):
        suite("pytest", None, None, ["--version"])

    assert "'it'\\''s'" in suite("pytest", None, None, ["it's"]).command
    assert "--shard=" in suite("vitest", None, None, ()).command


@pytest.mark.anyio
async def test_the_suite_becomes_one_job(server: MCPServer, synapse: FakeSynapse) -> None:
    arguments: dict[str, Any] = {"parts": 3, "cache": "py", "env": {"A": "b"}, "request_key": "tests"}
    first = await call(server, "run_tests", **arguments)
    again = await call(server, "run_tests", **arguments)

    assert (first["total"], again["job_id"], again["repeated"]) == (3, first["job_id"], True)
    assert [task["env"]["SYNAPSE_SHARD"] for task in synapse.tasks] == ["1", "2", "3"]
    assert {task["env"]["SYNAPSE_SHARDS"] for task in synapse.tasks} == {"3"}
    assert {(task["cache"], task["artifacts"][0], task["env"]["A"]) for task in synapse.tasks} == {
        ("py", JUNIT, "b")
    }
    assert "results" not in first

    synapse.status = "failed"
    synapse.outputs = {JUNIT: XML}
    results = (await call(server, "get_test_results", job_id=first["job_id"]))["results"]

    assert (results["tests"], results["failed"], results["parts_without_report"]) == (12, 6, [])

    synapse.outputs = {}
    results = (await call(server, "get_test_results", job_id=first["job_id"]))["results"]

    assert (results["tests"], results["parts_without_report"]) == (0, [1, 2, 3])


@pytest.mark.anyio
async def test_a_repeated_suite_keeps_its_parts(server: MCPServer, synapse: FakeSynapse) -> None:
    await call(server, "run_tests", parts=3, request_key="tests")
    again = await call(server, "run_tests", request_key="tests")

    assert (again["total"], again["repeated"]) == (3, True)


@pytest.mark.anyio
async def test_there_is_one_part_for_each_machine(server: MCPServer, synapse: FakeSynapse) -> None:
    await call(server, "run_tests", runner="custom", command="./test.sh")

    assert len(synapse.tasks) == 1
    assert "needs a command" in await refuse(server, "run_tests", runner="custom")


@pytest.mark.anyio
async def test_a_stage_takes_the_files_of_another(server: MCPServer, synapse: FakeSynapse) -> None:
    build = {"name": "build", "command": "make", "artifacts": ["dist/*"], "cache": "c"}
    ship = {"name": "ship", "command": "ls", "needs": ["build"], "files_from": ["build"]}
    await call(server, "run_workflow", stages=[build, ship])
    stages = synapse.workflows["wf-1"]["stages"]

    assert (stages[0]["cache"], stages[1]["files_from"]) == ("c", ["build"])
    assert "files_from" not in stages[0]
