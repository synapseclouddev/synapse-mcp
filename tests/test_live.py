import json
import os
import socket
import struct
import subprocess
import sys
import time
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from mcp import Client, StdioServerParameters
from starlette.testclient import TestClient

from synapse_mcp.config import OAuthConfig
from synapse_mcp.oauth.app import create_app
from tests.test_oauth import CLAUDE, DASHBOARD, ISSUER, Service, Synapse, answer, documents

BINARY = os.environ.get("SYNAPSE_TEST_BINARY", "")
MODULE = os.environ.get("SYNAPSE_TEST_MODULE", "")

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(not BINARY, reason="SYNAPSE_TEST_BINARY names no synapse program"),
]


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))

        return int(probe.getsockname()[1])


def until_ready(url: str, headers: dict[str, str] | None = None) -> Any:
    for _ in range(300):
        try:
            response = httpx2.get(url, headers=headers or {})

            if response.is_success and response.json():
                return response.json()

        except httpx2.HTTPError:
            pass

        time.sleep(0.1)

    raise AssertionError(f"{url} did not start")


def image() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0)
    pixels = zlib.compress((b"\0" + b"\x20\x40\x60" * 64) * 64)

    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")


@pytest.fixture(scope="module")
def cluster(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, str]]:
    home = tmp_path_factory.mktemp("home")
    files = tmp_path_factory.mktemp("files")
    url = f"http://127.0.0.1:{free_port()}"
    admin = "syn_admin_" + os.urandom(32).hex()
    headers = {"Authorization": f"Bearer {admin}"}
    env = {"HOME": str(home), "PATH": os.environ["PATH"]}

    processes = [
        subprocess.Popen(
            [BINARY, "server", "--bind", url.removeprefix("http://"), "--state", "memory"],
            env=env,
            stdout=subprocess.DEVNULL,
        )
    ]

    try:
        until_ready(url)

        login = {"email": "test@example.com", "password": os.urandom(16).hex()}
        created = httpx2.post(f"{url}/v1/cluster", json=login, headers=headers).raise_for_status().json()

        processes.append(
            subprocess.Popen(
                [BINARY, "agent", "--server", url, "--name", "live", "--key-file", str(home / "node.key")],
                env={**env, "SYNAPSE_TOKEN": created["join_token"]},
                stdout=subprocess.DEVNULL,
            )
        )
        until_ready(f"{url}/v1/nodes", headers)

        yield {
            "SYNAPSE_URL": url,
            "SYNAPSE_TOKEN": admin,
            "SYNAPSE_MCP_FILES": str(files),
            "SYNAPSE_MCP_OUTSIDE_CONTAINERS": "1",
            "PATH": env["PATH"],
        }

    finally:
        for process in reversed(processes):
            process.terminate()
            process.wait(10)


async def call(client: Client, tool: str, /, **arguments: Any) -> dict[str, Any]:
    result = await client.call_tool(tool, arguments)

    assert not result.is_error, result.content
    assert isinstance(result.structured_content, dict)

    return result.structured_content


def stdio(cluster: dict[str, str]) -> Client:
    return Client(StdioServerParameters(command=sys.executable, args=["-m", "synapse_mcp"], env=cluster))


async def test_command_over_stdio(cluster: dict[str, str]) -> None:
    async with stdio(cluster) as client:
        nodes = (await call(client, "list_nodes"))["nodes"]
        answer = await call(
            client, "run_command", command='echo "hello $WHO"', env={"WHO": "live"}, wait_secs=30
        )
        failed = await call(client, "run_command", command="echo broken; exit 3", wait_secs=30)
        task = await call(client, "get_task", task_id=failed["tasks"][0]["task_id"])
        jobs = await call(client, "list_jobs")

    assert [node["name"] for node in nodes] == ["live"]
    assert (answer["done"], answer["log"]["text"].strip()) == (1, "hello live")
    assert (failed["failed"], failed["log"]["text"].strip()) == (1, "broken")
    assert "failed" in [event["kind"] for event in task["events"]]
    assert jobs["total"] == 2
    assert cluster["SYNAPSE_TOKEN"] not in json.dumps([nodes, answer, failed, task, jobs])


async def test_the_key_of_an_application(cluster: dict[str, str]) -> None:
    headers = {"Authorization": f"Bearer {cluster['SYNAPSE_TOKEN']}"}

    def key(name: str, **rules: Any) -> dict[str, str]:
        body = {"name": name, "rules": rules}
        answer = httpx2.post(f"{cluster['SYNAPSE_URL']}/v1/applications", json=body, headers=headers)

        env = {**cluster, "SYNAPSE_TOKEN": answer.raise_for_status().json()["key"]}
        del env["SYNAPSE_MCP_OUTSIDE_CONTAINERS"]

        return env

    async with stdio(key("free", outside_containers=True, max_secs=60)) as client:
        answer = await call(
            client, "run_command", command="echo mine", timeout_secs=60, request_key="k", wait_secs=30
        )
        slow = await client.call_tool("run_command", {"command": "echo slow", "timeout_secs": 61})
        jobs = await call(client, "list_jobs")
        details = await call(client, "get_cluster")

    async with stdio(key("strict")) as client:
        refused = await client.call_tool("run_command", {"command": "echo outside"})
        none = await call(client, "list_jobs")

    assert answer["log"]["text"].strip() == "mine"
    assert "60 seconds" in str(slow.content)
    assert [job["application"] for job in jobs["items"]] == ["free"]
    assert details["application"]["rules"]["max_secs"] == 60
    assert "name an image" in str(refused.content)
    assert none["items"] == []


async def test_workflow_over_stdio(cluster: dict[str, str]) -> None:
    stages = [
        {"name": "build", "command": "echo shard $SYNAPSE_SHARD", "shards": 2},
        {"name": "after", "command": "echo after", "needs": ["build"]},
    ]

    async with stdio(cluster) as client:
        answer = await call(client, "run_workflow", stages=stages, wait_secs=40)
        job = await call(client, "get_job", job_id=answer["stages"][1]["job_id"])
        log = await call(client, "get_task_log", job_id=job["job_id"], task_id=job["tasks"][0]["task_id"])

        long = await call(client, "run_workflow", stages=[{"name": "long", "command": "sleep 300"}])
        cancelled = await call(client, "cancel_workflow", workflow_id=long["id"])

    assert answer["status"] == "done"
    assert log["text"].strip() == "after"
    assert cancelled["status"] == "cancelled"


async def test_project_over_stdio(cluster: dict[str, str]) -> None:
    folder = Path(cluster["SYNAPSE_MCP_FILES"]) / "project"
    (folder / "src").mkdir(parents=True)
    (folder / "src/name.txt").write_text("old\n")
    (folder / ".gitignore").write_text("dist/\n")
    (folder / ".env").write_text("A=1")

    command = "ls -a && echo new > src/name.txt && mkdir dist && cp src/name.txt dist/a.txt && exit 3"

    async with stdio(cluster) as client:
        answer = await call(
            client,
            "run_command",
            command=command,
            folder="project",
            artifacts=["dist/*"],
            return_patch=True,
            wait_secs=40,
        )
        saved = await call(client, "save_job_outputs", job_id=answer["job_id"], folder="saved")
        again = await call(client, "run_command", command="true", folder="project", wait_secs=40)
        keyed = {"command": "echo ok; echo 'error: broken'; exit 1", "request_key": "live"}
        first = await call(client, "run_command", **keyed, wait_secs=40)
        repeated = await call(client, "run_command", **keyed)
        errors = (await call(client, "get_job", job_id=first["job_id"]))["errors"]
        rest = await call(
            client, "get_task_log", job_id=first["job_id"], task_id=first["tasks"][0]["task_id"], start=3
        )

        long = await call(client, "run_command", command="sleep 300", wait_secs=0)
        cancelled = await call(client, "cancel_job", job_id=long["job_id"])

    assert (answer["finished"], answer["failed"]) == (True, 1)
    assert ".gitignore" in answer["log"]["text"] and ".env" not in answer["log"]["text"]
    assert list(answer["sent"]["left_out"]) == [".env"]
    assert len(saved["files"]) == 3
    assert (folder.parent / "saved/dist/a.txt").read_text() == "new\n"
    assert (again["done"], again["sent"]["files_sent"]) == (1, 0)
    assert (cancelled["finished"], cancelled["failed"]) == (True, 1)
    assert (repeated["repeated"], repeated["total"], repeated["job_id"]) == (True, 1, first["job_id"])
    assert "error: broken" in errors[0]["text"]
    assert (rest["text"], rest["end"]) == ("error: broken\n", rest["total"])

    patch = str(folder.parent / "saved/changes.patch")
    subprocess.run(["git", "apply", patch], cwd=folder, check=True, env={"PATH": cluster["PATH"]})  # noqa: S607

    assert (folder / "src/name.txt").read_text() == "new\n"


async def test_a_suite_over_stdio(cluster: dict[str, str]) -> None:
    folder = Path(cluster["SYNAPSE_MCP_FILES"]) / "suite"
    folder.mkdir()
    (folder / "test_a.py").write_text("def test_a():\n    assert True\n")
    (folder / "test_b.py").write_text("def test_b():\n    assert 1 == 2\n")

    async with stdio(cluster) as client:
        run = await call(
            client,
            "run_tests",
            command=f"'{sys.executable}' -m pytest -p no:cacheprovider",
            setup='echo seen >> "$SYNAPSE_CACHE/runs"',
            folder="suite",
            parts=2,
            cache="live",
        )
        job = await call(client, "get_test_results", job_id=run["job_id"], wait_secs=45)
        single = await call(client, "run_tests", command="true", folder="suite")
        kept = await call(
            client, "run_command", command='cat "$SYNAPSE_CACHE/runs"', cache="live", wait_secs=40
        )
        stages = [
            {"name": "build", "command": "echo part $SYNAPSE_SHARD > a", "shards": 2, "artifacts": ["a"]},
            {"name": "join", "command": "cat needs/build/*/a", "needs": ["build"], "files_from": ["build"]},
        ]
        joined = await call(client, "run_workflow", stages=stages, wait_secs=45)
        last = await call(client, "get_job", job_id=joined["stages"][1]["job_id"])
        log = await call(client, "get_task_log", job_id=last["job_id"], task_id=last["tasks"][0]["task_id"])

    results = job["results"]

    assert (job["total"], job["done"], job["failed"]) == (2, 1, 1)
    assert (results["tests"], results["passed"], results["failed"]) == (2, 1, 1)
    assert "test_b" in results["failures"][0]["name"] and "1 == 2" in results["failures"][0]["message"]
    assert single["total"] == 1
    assert kept["log"]["text"] == "seen\nseen\n"
    assert log["text"] == "part 1\npart 2\n"


@pytest.mark.skipif(not MODULE, reason="SYNAPSE_TEST_MODULE names no image-resize module")
async def test_wasm_over_stdio(cluster: dict[str, str]) -> None:
    files = Path(cluster["SYNAPSE_MCP_FILES"])

    (files / "task.wasm").write_bytes(Path(MODULE).read_bytes())
    (files / "one.png").write_bytes(image())

    async with stdio(cluster) as client:
        answer = await call(
            client,
            "run_wasm",
            module={"path": "task.wasm"},
            inputs=[{"name": "one.png", "path": "one.png"}],
            args=["/in", "/out", "16"],
            wait_secs=45,
        )
        task = answer["tasks"][0]

        await call(
            client, "save_task_output", task_id=task["task_id"], name=task["outputs"][0], path="small/one.png"
        )

    assert answer["done"] == 1
    assert (files / "small/one.png").read_bytes().startswith(b"\x89PNG")


async def test_command_over_http(cluster: dict[str, str]) -> None:
    port = free_port()
    gate = os.urandom(32).hex()

    process = subprocess.Popen(
        [sys.executable, "-m", "synapse_mcp", "--transport", "http", "--port", str(port)],
        env={**cluster, "SYNAPSE_MCP_TOKEN": gate},
    )
    url = f"http://127.0.0.1:{port}/mcp"

    try:
        for _ in range(100):
            try:
                assert httpx2.post(url).status_code == 401
                break

            except httpx2.ConnectError:
                time.sleep(0.1)

        async with Client(url, auth=Bearer(gate)) as client:
            answer = await call(client, "run_command", command="echo over http", wait_secs=30)

        assert answer["log"]["text"].strip() == "over http"

    finally:
        process.terminate()
        process.wait(10)


class Bearer(httpx2.Auth):
    def __init__(self, token: str) -> None:
        self._token = token

    def auth_flow(self, request: httpx2.Request) -> Any:
        request.headers["Authorization"] = f"Bearer {self._token}"

        yield request


async def test_machine_tools_over_stdio(cluster: dict[str, str]) -> None:
    async with stdio(cluster) as client:
        info = await call(client, "get_cluster")
        guide = await call(client, "add_machine")
        key = (await call(client, "list_nodes"))["nodes"][0]["key"]

        await call(client, "drain_node", key=key)
        drained = (await call(client, "list_nodes"))["nodes"][0]["drained"]
        await call(client, "resume_node", key=key)
        resumed = (await call(client, "list_nodes"))["nodes"][0]["drained"]

        await call(client, "revoke_node", key=key)
        left = (await call(client, "list_nodes"))["nodes"]

    assert info["nodes"] == 1
    assert "syn_join_" not in json.dumps([info, guide])
    assert (drained, resumed, left) == (True, False, [])


class Dashboard(Synapse):
    """Signs people in to a real server, as the dashboard does."""

    def __init__(self, url: str) -> None:
        super().__init__()

        self.url = url
        self.owners: dict[str, tuple[str, str]] = {}

    def create(self, email: str) -> str:
        admin, password = "syn_admin_" + os.urandom(32).hex(), os.urandom(16).hex()
        owner = {"email": email, "password": password}

        httpx2.post(f"{self.url}/v1/cluster", json=owner, headers=bearer(admin)).raise_for_status()
        session = httpx2.post(f"{self.url}/v1/sessions", json=owner).raise_for_status().json()["token"]
        self.owners[email] = (admin, session)

        return admin

    def share(self, email: str, secret_sha256: str) -> str:
        response = httpx2.post(
            f"{self.url}/v1/sessions/share",
            json={"secret_sha256": secret_sha256},
            headers=bearer(self.owners[email][1]),
        )

        return str(response.raise_for_status().json()["code"])


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("address", [DASHBOARD, ""], ids=["dashboard", "token"])
def test_people_sign_in_with_a_real_server(cluster: dict[str, str], address: str) -> None:
    url = cluster["SYNAPSE_URL"]
    dashboard = Dashboard(url)
    emails = [f"{name}-{os.urandom(4).hex()}@example.com" for name in ("ana", "eva")]
    admins = {email: dashboard.create(email) for email in emails}
    app = create_app(OAuthConfig(url, ISSUER, address), documents=httpx2.MockTransport(documents))

    with TestClient(app, base_url=ISSUER, follow_redirects=False) as client:
        service = Service(client, dashboard)

        def connect(email: str) -> dict[str, Any]:
            back = service.allow(email) if address else service.enter(admins[email])

            return dict(service.exchange(answer(back)["code"]).json())

        if not address:
            assert service.enter("syn_admin_" + os.urandom(32).hex()).status_code == 401

        tokens = [connect(email) for email in emails]
        owners = [service.call(it["access_token"], "get_cluster")["structuredContent"] for it in tokens]
        fresh = service.refresh(tokens[0]["refresh_token"]).json()

        assert [owner["email"] for owner in owners] == emails
        assert service.call(fresh["access_token"], "list_nodes")["structuredContent"] == {"nodes": []}

        client.post("/revoke", data={"token": fresh["refresh_token"], "client_id": CLAUDE})

        assert service.rpc(fresh["access_token"]).status_code == 401
        assert service.rpc(tokens[1]["access_token"]).status_code == 200
