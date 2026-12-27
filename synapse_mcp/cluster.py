import os
import re
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from types import TracebackType
from typing import Any, Literal, Self, cast

import anyio
import httpx2

from synapse_mcp.client import MAX_FILE, Client
from synapse_mcp.config import (
    DEFAULT_URL,
    check_token,
    is_loopback,
    parse_url,
    read_login,
    refuse_join,
)
from synapse_mcp.errors import SynapseError
from synapse_mcp.models import FUEL, Placement, Stage, command_fields, command_labels
from synapse_mcp.store import Store
from synapse_mcp.types import (
    ClusterDetails,
    Job,
    JobPage,
    LogChunk,
    MachineGuide,
    Node,
    TaskDetail,
    Workflow,
    WorkflowSummary,
)

POLL_SECS = 1.0
LOG_BYTES = 16 << 10
NODE_KEY = r"^[0-9a-f]{12,64}$"
JOIN_PLACEHOLDER = "<JOIN_TOKEN>"
INSTALL_AGENT = "cargo install --locked --git https://github.com/synapseclouddev/synapse synapse-cli"
DETAILS = tuple(key for key in ClusterDetails.__annotations__ if key != "url")


class Cluster:
    """A Synapse cluster.

    Without `token`, it takes SYNAPSE_TOKEN or the login stored by `synapse-mcp login`. A stored token
    only goes to the address it was stored with. Every method raises `SynapseError`.

    `wait` is the number of seconds a method follows the work before it answers. The work goes on after.
    """

    def __init__(
        self,
        url: str | None = None,
        token: str | None = None,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        if token is None:
            env = {**os.environ, **({"SYNAPSE_URL": url} if url else {})}
            login = read_login(env, Store(os.environ).load)
            url, token = login.url, login.token

        else:
            url = parse_url(url or os.environ.get("SYNAPSE_URL") or DEFAULT_URL)
            token = refuse_join(check_token(token, "the token"))

        self.url = url
        self._client = Client(url, token, transport)

    @classmethod
    async def login(
        cls,
        email: str,
        password: str,
        url: str = DEFAULT_URL,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> Self:
        """Open a session of the owner of a cluster. It lasts 7 days and is not stored."""
        url = parse_url(url)
        client = Client(url, None, transport, secrets=(password,))

        try:
            token = await client.sign_in(email, password)

        finally:
            await client.aclose()

        return cls(url, token, transport=transport)

    @classmethod
    async def forgot_password(
        cls,
        email: str,
        url: str = DEFAULT_URL,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        """Ask for a link to choose a new password. The answer does not say whether the email exists."""
        client = Client(parse_url(url), None, transport)

        try:
            await client.forgot_password(email)

        finally:
            await client.aclose()

    @classmethod
    async def reset_password(
        cls,
        recovery: str,
        password: str,
        url: str = DEFAULT_URL,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        """Set a new password with the token of a recovery email. Every session ends."""
        client = Client(parse_url(url), None, transport, secrets=(recovery, password))

        try:
            await client.reset_password(recovery, password)

        finally:
            await client.aclose()

    def __repr__(self) -> str:
        return f"Cluster(url={self.url!r})"

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def logout(self) -> None:
        """End the session of `login`. An admin token cannot be ended."""
        await self._client.sign_out()

    async def info(self) -> dict[str, Any]:
        """The limits of the cluster and its join token, which is a secret."""
        return await self._client.info()

    async def change_password(self, current: str, password: str) -> None:
        """Change the password of the owner. Every session ends, also the one of this object."""
        self._client.redact(current, password)

        await self._client.change_password(current, password)

    async def details(self) -> ClusterDetails:
        """The owner, use and limits of the cluster, without the join token."""
        info = await self._client.info()
        known = {key: info[key] for key in DETAILS if key in info}

        return cast(ClusterDetails, {"url": self.url, **known})

    async def add_machine(self, *, show_join_token: bool = False) -> MachineGuide:
        """How to add a machine. The join token is a secret and is left out unless asked for."""
        token = JOIN_PLACEHOLDER

        if show_join_token:
            info = await self._client.info()
            token = str(info.get("join_token") or "")

            if not token:
                raise SynapseError(f"{self.url} did not give a join token")

        host = httpx2.URL(self.url).host

        return {
            "server": self.url,
            "reachable_by_other_machines": not is_loopback(host),
            "install": INSTALL_AGENT,
            "agent": f"synapse agent --server {self.url} --token {token}",
            "browser": f"{self.url}/join",
            "join_token_included": show_join_token,
        }

    async def nodes(self) -> list[Node]:
        return cast(list[Node], await self._client.nodes())

    async def drain(self, key: str) -> None:
        """Give a machine no new work. `key` is the one of `nodes`."""
        await self._client.drain(_node_key(key))

    async def resume(self, key: str) -> None:
        """Give work to a drained machine again."""
        await self._client.resume(_node_key(key))

    async def revoke(self, key: str) -> None:
        """Remove a machine for good. Its key is never admitted again."""
        await self._client.revoke(_node_key(key))

    async def run(
        self,
        command: str,
        *,
        image: str | None = None,
        shell: Literal["sh", "cmd"] = "sh",
        env: Mapping[str, str] | None = None,
        placement: Placement | None = None,
        timeout_secs: int = 3600,
        wait_for_node: bool = False,
        wait: float = 0,
    ) -> Job:
        """Run a command on one machine, without a sandbox. A finished job carries the end of its log."""
        if not command.strip():
            raise SynapseError("the command is empty")

        placement = placement or Placement()
        task = {
            **placement.fields(),
            **command_fields(command, image, shell, dict(env or {})),
            "runs_on": command_labels(placement.runs_on, image, shell),
            "job_id": _job_id(),
            "module_sha": "",
            "args": [],
            "input_names": [],
            "limits": {"memory_mb": placement.memory_mb, "fuel": 0, "timeout_secs": timeout_secs},
            "wait_for_node": wait_for_node,
        }

        task_id = await self._send(task, {})
        job = await self.job(str(task["job_id"]), wait=wait)

        if job["finished"]:
            job["log"] = await self.log(job["job_id"], task_id)

        return job

    async def upload_module(self, module: bytes) -> str:
        """Send a WebAssembly module and return the hash that `submit` takes."""
        return await self._client.upload_module(module)

    async def submit(
        self,
        module: bytes | str,
        inputs: Mapping[str, bytes] | None = None,
        *,
        args: Sequence[str] = ("/in", "/out"),
        batch_size: int | None = None,
        placement: Placement | None = None,
        timeout_secs: int = 300,
        validate: bool = False,
        wait_for_node: bool = False,
        wait: float = 0,
    ) -> Job:
        """Run a WebAssembly module, in a sandbox without network, on input files.

        `module` is its bytes or the hash of one sent before. Each `batch_size` inputs make one task.
        """
        files = dict(inputs or {})
        names = list(files)
        sha = module if isinstance(module, str) else await self.upload_module(module)
        size = batch_size or max(len(names), 1)
        batches = [names[start : start + size] for start in range(0, len(names), size)] or [[]]
        placement = placement or Placement()
        job_id = _job_id()

        for batch in batches:
            task = {
                **placement.fields(),
                "job_id": job_id,
                "module_sha": sha,
                "args": ["task", *args],
                "input_names": batch,
                "limits": {
                    "memory_mb": placement.memory_mb or 512,
                    "fuel": FUEL,
                    "timeout_secs": timeout_secs,
                },
                "validate": validate,
                "wait_for_node": wait_for_node,
            }

            await self._send(task, {name: files[name] for name in batch})

        job = await self.job(job_id, wait=wait)
        job["module_sha"] = sha

        return job

    async def job(self, job_id: str, *, wait: float = 0) -> Job:
        job = await _wait(lambda: self._client.job(job_id), _job_finished, wait)

        if not job["total"]:
            raise SynapseError(f"no such job: {job_id}")

        return cast(Job, {**job, "finished": _job_finished(job)})

    async def jobs(
        self,
        *,
        status: Literal["running", "queued", "done", "failed"] | None = None,
        search: str | None = None,
        node: str | None = None,
        limit: int = 20,
        cursor: str | None = None,
    ) -> JobPage:
        values = {"status": status, "search": search, "node": node, "limit": limit, "cursor": cursor}
        params = {key: value for key, value in values.items() if value is not None}

        return cast(JobPage, await self._client.jobs(params))

    async def task(self, task_id: int) -> TaskDetail:
        return cast(TaskDetail, await self._client.task(task_id))

    async def log(
        self, job_id: str, task_id: int, *, max_bytes: int = LOG_BYTES, before: int | None = None
    ) -> LogChunk:
        """The last lines of the output of a command, also while it runs."""
        return cast(LogChunk, await self._client.task_log(job_id, task_id, max_bytes, before))

    async def output(self, task_id: int, name: str, *, max_bytes: int = MAX_FILE) -> bytes:
        return await self._client.output(task_id, name, max_bytes)

    async def run_workflow(
        self,
        stages: Sequence[Stage | Mapping[str, Any]],
        *,
        wait_for_node: bool = False,
        wait: float = 0,
    ) -> Workflow:
        """Run commands as stages that depend on each other."""
        checked = [Stage.model_validate(stage) for stage in stages]
        payload = [{**stage.payload(), "wait_for_node": wait_for_node} for stage in checked]
        workflow_id = await self._client.create_workflow(payload)

        return await self.workflow(workflow_id, wait=wait)

    async def workflow(self, workflow_id: str, *, wait: float = 0) -> Workflow:
        workflow = await _wait(lambda: self._client.workflow(workflow_id), _workflow_finished, wait)

        return cast(Workflow, {**workflow, "finished": _workflow_finished(workflow)})

    async def workflows(self) -> list[WorkflowSummary]:
        return cast(list[WorkflowSummary], await self._client.workflows())

    async def cancel_workflow(self, workflow_id: str) -> Workflow:
        """Stop a workflow and kill its commands. A job of `run` or `submit` cannot be cancelled."""
        await self._client.cancel_workflow(workflow_id)

        return await self.workflow(workflow_id)

    async def _send(self, task: dict[str, Any], files: dict[str, bytes]) -> int:
        task_id = await self._client.create_task(task)

        try:
            for name, content in files.items():
                await self._client.upload_input(task_id, name, content)

            await self._client.start_task(task_id)

        except SynapseError as error:
            raise SynapseError(
                f"task {task_id} of job {task['job_id']} may not have started: {error}"
            ) from None

        return task_id


def _node_key(key: str) -> str:
    if not re.fullmatch(NODE_KEY, key):
        raise SynapseError("a node key has 12 or more hexadecimal characters: take it from the list of nodes")

    return key


def _job_id() -> str:
    return f"mcp-{uuid.uuid4().hex}"


def _job_finished(job: Mapping[str, Any]) -> bool:
    return bool(job["done"] + job["failed"] == job["total"])


def _workflow_finished(workflow: Mapping[str, Any]) -> bool:
    return bool(workflow["status"] != "running")


async def _wait(
    read: Callable[[], Awaitable[dict[str, Any]]],
    finished: Callable[[dict[str, Any]], bool],
    wait: float,
) -> dict[str, Any]:
    deadline = time.monotonic() + wait
    value = await read()

    while not finished(value) and time.monotonic() < deadline:
        await anyio.sleep(POLL_SECS)
        value = await read()

    return value
