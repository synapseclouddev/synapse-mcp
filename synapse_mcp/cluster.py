import hashlib
import os
import re
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from types import TracebackType
from typing import Any, Literal, NamedTuple, Self, TypeVar, cast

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
from synapse_mcp.errors import ServerError, SynapseError
from synapse_mcp.models import FUEL, Placement, Stage, command_fields, command_labels, file_fields
from synapse_mcp.project import BATCH_BYTES, Folder, ProjectFile, batches, pack, scan
from synapse_mcp.repository import check_source, with_checkout, with_git
from synapse_mcp.store import Store
from synapse_mcp.testing import REPORTS, Runner, merge, read_report, suite
from synapse_mcp.types import (
    ClusterDetails,
    Freed,
    Job,
    JobPage,
    LogChunk,
    MachineGuide,
    Node,
    Notes,
    Report,
    SentProject,
    TaskDetail,
    Translation,
    Workflow,
    WorkflowSummary,
)

POLL_SECS = 1.0
POLL_MAX_SECS = 5.0
POLL_GROWTH = 1.5
LOG_BYTES = 16 << 10
END_BYTES = 4 << 10
ERROR_BYTES = 8 << 10
LOG_WAIT = 25
LEFT_OUT_SHOWN = 50
CONFLICT = 409
TIMES = ("created_ms", "started_ms", "finished_ms")
MAX_PARTS = 100
MAX_REPORT = 16 << 20
FAILURES_SHOWN = 20
OUTPUTS_SHOWN = 50
NODE_KEY = r"^[0-9a-f]{12,64}$"
JOIN_PLACEHOLDER = "<JOIN_TOKEN>"
INSTALL_AGENT = "cargo install --locked --git https://github.com/synapseclouddev/synapse synapse-cli"
Work = TypeVar("Work", Job, Workflow)
Progress = Callable[[float, float, str], Awaitable[None]]

DETAILS = tuple(key for key in ClusterDetails.__annotations__ if key != "url")


class State(NamedTuple):
    finished: bool
    ended: int
    total: int
    message: str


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

    async def install(self, key: str, tool: str) -> None:
        """Ask a machine to install one tool of the catalog. `nodes` shows how it goes."""
        await self._client.install(_node_key(key), tool)

    async def send_project(self, folder: str | Path) -> SentProject:
        """Send a folder and return the `project` that `run` and `run_workflow` take.

        Only what the server does not have travels. It leaves out what Git ignores and what looks like a
        secret, and says so in `left_out`.
        """
        root = Path(folder).expanduser().resolve()

        if not root.is_dir():
            raise SynapseError(f"no such folder: {folder}")

        limit = int((await self._client.info()).get("max_upload_bytes") or MAX_FILE)
        found = await anyio.to_thread.run_sync(scan, root, limit)
        files = {file.sha: file for file in found.files}

        try:
            missing = await self._client.missing_files(list(files))

        except ServerError as error:
            if error.status in (404, 405):
                raise SynapseError("this Synapse server is too old for project folders: update it") from None

            raise

        wanted = [files[sha] for sha in missing if sha in files]

        for batch in batches(wanted, min(limit, BATCH_BYTES)):
            await self._client.upload_files(await anyio.to_thread.run_sync(_pack, found, batch))

        project = await self._client.create_project([file.payload() for file in found.files])

        return {
            "project": project,
            "files": len(found.files),
            "bytes": sum(file.size for file in found.files),
            "files_sent": len(wanted),
            "bytes_sent": sum(file.size for file in wanted),
            "left_out": dict(list(found.left_out.items())[:LEFT_OUT_SHOWN]),
            "left_out_total": len(found.left_out),
        }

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
        project: str | None = None,
        repository: str | None = None,
        ref: str | None = None,
        artifacts: Sequence[str] = (),
        return_patch: bool = False,
        cache: str | None = None,
        request_key: str | None = None,
        wait: float = 0,
        progress: Progress | None = None,
    ) -> Job:
        """Run a command on one machine, without a sandbox.

        A finished job carries the end of its log, or its errors when it failed.

        It starts in the folder of `project`, in a copy of `repository` at `ref` that the machine fetches, or in
        an empty one. The files that match `artifacts` and, with
        `return_patch`, a `changes.patch` become outputs of the task, also when the command fails. `cache`
        names a folder that stays on the machine between runs, at $SYNAPSE_CACHE.

        With a `request_key`, the same call again finds the first job in place of running it twice.
        """
        if not command.strip():
            raise SynapseError("the command is empty")

        check_source(repository, ref, project, return_patch)
        command = with_checkout(command, repository, ref, image, shell)
        placement = with_git(placement or Placement(), repository, image)

        task = {
            **_command_task(command, image, shell, env, placement, timeout_secs, wait_for_node),
            **file_fields(project, artifacts, return_patch, cache),
            **self._named(request_key),
        }

        task_id, notes = await self._send(task, {})
        job = await self.job(str(task["job_id"]), wait=wait, progress=progress)

        if job["finished"]:
            failed = bool(job["failed"])
            size = ERROR_BYTES if failed else END_BYTES
            job["log"] = await self.log(job["job_id"], task_id, max_bytes=size, errors=failed)

        return _noted(job, notes)

    async def run_tests(
        self,
        runner: Runner = "pytest",
        *,
        command: str | None = None,
        setup: str | None = None,
        paths: Sequence[str] = (),
        parts: int | None = None,
        project: str | None = None,
        repository: str | None = None,
        ref: str | None = None,
        image: str | None = None,
        env: Mapping[str, str] | None = None,
        placement: Placement | None = None,
        artifacts: Sequence[str] = (),
        cache: str | None = None,
        timeout_secs: int = 3600,
        wait_for_node: bool = False,
        request_key: str | None = None,
        wait: float = 0,
        progress: Progress | None = None,
    ) -> Job:
        """Split a test suite in `parts`, one for each machine by default, and join their reports.

        `setup` runs before the tests in each part. A `custom` runner is a command that reads SYNAPSE_SHARD,
        from 1, and SYNAPSE_SHARDS, and may write a JUnit report to synapse-report.xml. A finished job has
        `results`, and so has `test_results` later.
        """
        check_source(repository, ref, project, False)
        placement = with_git(placement or Placement(), repository, image)
        split = suite(runner, command, setup, paths)
        script = with_checkout(split.command, repository, ref, image)
        common = {
            **_command_task(script, image, "sh", env, placement, timeout_secs, wait_for_node),
            **file_fields(project, [*split.artifacts, *artifacts], False, cache),
            "job_id": self._named(request_key)["job_id"],
        }
        variables = common["env"]
        total = parts or await self._parts_for(common, placement, request_key)
        notes: Notes = {}

        for part in range(1, total + 1):
            shard = {"SYNAPSE_SHARD": str(part), "SYNAPSE_SHARDS": str(total)}
            key = {"request_key": f"{request_key}/{part}"} if request_key else {}
            _, notes = await self._send({**common, "env": {**variables, **shard}, **key}, {})

        job = await self.job(str(common["job_id"]), wait=wait, progress=progress)

        return _noted(await self.test_results(job), notes)

    async def test_results(self, job: Job | str, *, wait: float = 0, progress: Progress | None = None) -> Job:
        """A job of `run_tests` with the joined reports of the parts that ended."""
        found = await self.job(job, wait=wait, progress=progress) if isinstance(job, str) else job
        parts: list[tuple[int, Report]] = []
        silent: list[int] = []

        for task in found["tasks"]:
            if task["status"] not in ("done", "failed"):
                continue

            name = next((name for name in REPORTS if name in task["outputs"]), None)

            if name:
                content = await self.output(task["task_id"], name, max_bytes=MAX_REPORT)
                parts.append((task["task_id"], await anyio.to_thread.run_sync(read_report, name, content)))

            elif task["status"] == "failed":
                silent.append(task["task_id"])

        if not parts and not silent:
            return found

        results = {**merge(parts, FAILURES_SHOWN), "parts_without_report": silent}

        return cast(Job, {**found, "results": results})

    async def _parts_for(self, task: Mapping[str, Any], placement: Placement, request_key: str | None) -> int:
        """The parts of the first request with this key, or one for each machine."""
        sent = 0

        if request_key:
            try:
                sent = int((await self._client.job(str(task["job_id"])))["total"])

            except ServerError as error:
                if error.status != 404:
                    raise

        return sent or await self._machines_for(task["runs_on"], placement)

    async def _machines_for(self, labels: Sequence[str], placement: Placement) -> int:
        """How many machines could take a part now."""
        able = 0

        for node in await self._client.nodes():
            known = {*node.get("labels", []), f"node:{node['name']}"}
            free = node["state"] in ("online", "busy") and node["shell"] and not node.get("drained")
            free = free and ("docker" in labels or not node.get("containers_only"))

            found = {tool["name"] for tool in node.get("tools", [])}
            fits = known.issuperset(labels) and found.issuperset(placement.requires)

            if free and fits and not known.intersection(placement.avoid):
                able += 1

        return min(max(able, 1), MAX_PARTS)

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
        request_key: str | None = None,
        wait: float = 0,
        progress: Progress | None = None,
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
        common = {"job_id": self._named(request_key)["job_id"]}
        notes: Notes = {}

        for number, batch in enumerate(batches):
            task = {
                **placement.fields(),
                **common,
                **({"request_key": f"{request_key}/{number}"} if request_key else {}),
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

            _, notes = await self._send(task, {name: files[name] for name in batch})

        job = await self.job(str(common["job_id"]), wait=wait, progress=progress)
        job["module_sha"] = sha

        return _noted(job, notes)

    async def job(self, job_id: str, *, wait: float = 0, progress: Progress | None = None) -> Job:
        job = await _wait(lambda: self._client.job(job_id), _job_state, wait, progress)

        if not job["total"]:
            raise SynapseError(f"no such job: {job_id}")

        return cast(Job, {**job, "finished": _job_finished(job)})

    async def times(self, job_id: str) -> dict[str, int | None]:
        """When a job was created, started and finished. Nothing when the server cannot tell."""
        try:
            job = await self._client.job_history(job_id)

        except SynapseError:
            return {}

        return {name: job.get(name) for name in TIMES}

    async def jobs(
        self,
        *,
        status: Literal["running", "queued", "done", "failed"] | None = None,
        search: str | None = None,
        node: str | None = None,
        application: str | None = None,
        limit: int = 20,
        cursor: str | None = None,
    ) -> JobPage:
        values = {
            "status": status,
            "search": search,
            "node": node,
            "application": application,
            "limit": limit,
            "cursor": cursor,
        }
        params = {key: value for key, value in values.items() if value is not None}

        return cast(JobPage, await self._client.jobs(params))

    async def task(self, task_id: int) -> TaskDetail:
        return cast(TaskDetail, await self._client.task(task_id))

    async def log(
        self,
        job_id: str,
        task_id: int,
        *,
        max_bytes: int = LOG_BYTES,
        before: int | None = None,
        start: int | None = None,
        errors: bool = False,
        wait: int = 0,
    ) -> LogChunk:
        """The last lines of the output of a command, also while it runs.

        `start` reads forward from a position: pass the `end` of the last answer to get only what is new, and
        `wait`, up to 25 seconds, to hold for it. `errors` returns only the lines around errors.
        """
        if errors and (before is not None or start is not None):
            raise SynapseError("the errors come from the whole log: leave the position out")

        if before is not None and start is not None:
            raise SynapseError("give before or start, not both")

        params: dict[str, str | int] = {"bytes": max_bytes}

        if before is not None:
            params["before"] = before

        if start is not None:
            params |= {"from": start, "wait": min(wait, LOG_WAIT)}

        if errors:
            params["errors"] = "true"

        return cast(LogChunk, await self._client.task_log(job_id, task_id, params))

    async def cancel(self, job_id: str) -> Job:
        """Stop a job of `run` or `submit`: kill what runs and start nothing else."""
        await self._client.cancel_job(job_id)

        return await self.job(job_id)

    async def free(self, job_id: str) -> Freed:
        """Delete the output files of a finished job. Its logs and its history stay."""
        return await self._free(lambda: self._client.free_job(job_id), lambda: self.job(job_id))

    async def output(self, task_id: int, name: str, *, max_bytes: int = MAX_FILE) -> bytes:
        """One output file of a task. When it is missing, the error names the ones the task has."""
        try:
            return await self._client.output(task_id, name, max_bytes)

        except ServerError as error:
            if error.status != 404:
                raise

            names = (await self.task(task_id))["outputs"]
            has = ", ".join(names[:OUTPUTS_SHOWN]) or "no outputs"
            more = f" and {len(names) - OUTPUTS_SHOWN} more" if len(names) > OUTPUTS_SHOWN else ""

            raise ServerError(404, f"{error.reason}. Task {task_id} has: {has}{more}") from None

    async def run_workflow(
        self,
        stages: Sequence[Stage | Mapping[str, Any]],
        *,
        wait_for_node: bool = False,
        project: str | None = None,
        repository: str | None = None,
        ref: str | None = None,
        request_key: str | None = None,
        wait: float = 0,
        progress: Progress | None = None,
    ) -> Workflow:
        """Run commands as stages that depend on each other.

        Each one starts in a new copy of `project`, or of `repository` at `ref`.
        """
        checked = [Stage.model_validate(stage) for stage in stages]
        check_source(repository, ref, project, any(stage.return_patch for stage in checked))
        checked = [_from_repository(stage, repository, ref) for stage in checked]
        common = {"wait_for_node": wait_for_node, **file_fields(project)}
        payload = [{**stage.payload(), **common} for stage in checked]
        body = {"stages": payload, **({"request_key": request_key} if request_key else {})}
        workflow_id, notes = await self._client.create_workflow(body)

        return _noted(await self.workflow(workflow_id, wait=wait, progress=progress), notes)

    async def translate_workflow(
        self,
        text: str,
        *,
        repository: str | None = None,
        ref: str | None = None,
        inputs: Mapping[str, str] | None = None,
    ) -> Translation:
        """Turn a Synapse, GitHub Actions or Jenkins pipeline into stages. Nothing runs."""
        given = {"text": text, "repository": repository, "ref": ref, "inputs": dict(inputs or {})}
        body = {key: value for key, value in given.items() if value}

        try:
            answer = cast(Translation, await self._client.translate_workflow(body))

        except ServerError as error:
            if error.status in (404, 405):
                raise SynapseError(
                    "this Synapse server is too old to import pipelines: update the server"
                ) from None

            raise

        if problem := answer["problem"]:
            places = (("line", problem.get("line")), ("column", problem.get("column")))
            place = ", ".join(f"{name} {number}" for name, number in places if number is not None)
            where = f" at {place}" if place else ""

            raise SynapseError(f"the pipeline cannot be imported{where}: {problem['message']}")

        return answer

    async def run_translation(
        self,
        translation: Translation,
        *,
        wait_for_node: bool = False,
        request_key: str | None = None,
        wait: float = 0,
        progress: Progress | None = None,
    ) -> Workflow:
        """Run the stages of `translate_workflow` as the server wrote them."""
        stages = translation["stages"]

        if not stages:
            raise SynapseError("the pipeline has no stage to run")

        if wait_for_node:
            stages = [{**stage, "wait_for_node": True} for stage in stages]

        body = {"stages": stages, **({"request_key": request_key} if request_key else {})}
        workflow_id, notes = await self._client.create_workflow(body)

        return _noted(await self.workflow(workflow_id, wait=wait, progress=progress), notes)

    async def workflow(
        self, workflow_id: str, *, wait: float = 0, progress: Progress | None = None
    ) -> Workflow:
        workflow = await _wait(lambda: self._client.workflow(workflow_id), _workflow_state, wait, progress)

        return cast(Workflow, {**workflow, "finished": _workflow_finished(workflow)})

    async def workflows(self) -> list[WorkflowSummary]:
        return cast(list[WorkflowSummary], await self._client.workflows())

    async def cancel_workflow(self, workflow_id: str) -> Workflow:
        """Stop a workflow and kill its commands."""
        await self._client.cancel_workflow(workflow_id)

        return await self.workflow(workflow_id)

    async def free_workflow(self, workflow_id: str) -> Freed:
        """Delete the output files of all the stages of a finished workflow. Its logs and history stay."""
        return await self._free(
            lambda: self._client.free_workflow(workflow_id), lambda: self.workflow(workflow_id)
        )

    async def _free(
        self, delete: Callable[[], Awaitable[int]], read: Callable[[], Awaitable[object]]
    ) -> Freed:
        try:
            return {"freed_bytes": await delete()}

        except ServerError as error:
            if error.status not in (403, 404, 405):
                raise

            await read()

            raise SynapseError(f"this Synapse server cannot delete files: update it ({error})") from None

    def _named(self, request_key: str | None) -> dict[str, str]:
        """The id of a new job. The same request key of the same application gives the same id."""
        if request_key is None:
            return {"job_id": f"mcp-{uuid.uuid4().hex}"}

        if not request_key:
            raise SynapseError("the request key is empty")

        digest = hashlib.sha256((self._client.application() + request_key).encode()).hexdigest()

        return {"job_id": f"mcp-{digest[:32]}", "request_key": request_key}

    async def _send(self, task: dict[str, Any], files: dict[str, bytes]) -> tuple[int, Notes]:
        task_id, notes = await self._client.create_task(task)

        try:
            for name, content in files.items():
                await self._client.upload_input(task_id, name, content)

            await self._client.start_task(task_id)

        except SynapseError as error:
            if notes.get("repeated") and isinstance(error, ServerError) and error.status == CONFLICT:
                return task_id, notes

            raise SynapseError(
                f"task {task_id} of job {task['job_id']} may not have started: {error}"
            ) from None

        return task_id, notes


def _command_task(
    command: str,
    image: str | None,
    shell: str,
    env: Mapping[str, str] | None,
    placement: Placement,
    timeout_secs: int,
    wait_for_node: bool,
) -> dict[str, Any]:
    return {
        **placement.fields(),
        **command_fields(command, image, shell, dict(env or {})),
        "runs_on": command_labels(placement.runs_on, image, shell),
        "module_sha": "",
        "args": [],
        "input_names": [],
        "limits": {"memory_mb": placement.memory_mb, "fuel": 0, "timeout_secs": timeout_secs},
        "wait_for_node": wait_for_node,
    }


def _from_repository(stage: Stage, repository: str | None, ref: str | None) -> Stage:
    command = with_checkout(stage.command, repository, ref, stage.image, stage.shell)

    return with_git(stage, repository, stage.image).model_copy(update={"command": command})


def _pack(folder: Folder, files: Sequence[ProjectFile]) -> bytes:
    return pack([folder.read(file) for file in files])


def _node_key(key: str) -> str:
    if not re.fullmatch(NODE_KEY, key):
        raise SynapseError("a node key has 12 or more hexadecimal characters: take it from the list of nodes")

    return key


def _noted(work: Work, notes: Notes) -> Work:
    return cast(Work, {**work, **notes})


def _job_finished(job: Mapping[str, Any]) -> bool:
    return bool(job["done"] + job["failed"] == job["total"])


def _workflow_finished(workflow: Mapping[str, Any]) -> bool:
    return bool(workflow["status"] != "running")


def _job_state(job: Mapping[str, Any]) -> State:
    ended = job["done"] + job["failed"]
    message = f"{job['running']} running, {job['failed']} failed"

    return State(_job_finished(job), ended, job["total"], message)


def _workflow_state(workflow: Mapping[str, Any]) -> State:
    states = [stage.get("state") for stage in workflow["stages"]]
    running = [stage["name"] for stage in workflow["stages"] if stage.get("state") == "running"]
    ended = sum(state not in (None, "waiting", "queued", "running") for state in states)

    return State(_workflow_finished(workflow), ended, len(states), f"running: {', '.join(running) or 'none'}")


async def _wait(
    read: Callable[[], Awaitable[dict[str, Any]]],
    state: Callable[[dict[str, Any]], State],
    wait: float,
    progress: Progress | None,
) -> dict[str, Any]:
    deadline = time.monotonic() + wait
    value = await read()
    now = state(value)
    delay = POLL_SECS

    while not now.finished and (left := deadline - time.monotonic()) > 0:
        if progress:
            await progress(now.ended, now.total, now.message)

        await anyio.sleep(min(delay, left))
        delay = min(delay * POLL_GROWTH, POLL_MAX_SECS)
        value = await read()
        now = state(value)

    return value
