import time
from collections.abc import Mapping
from typing import Annotated, Any, Literal

from mcp_types import ToolAnnotations
from pydantic import Field

from synapse_mcp.cluster import Cluster
from synapse_mcp.errors import SynapseError
from synapse_mcp.models import ARTIFACTS, CACHE, PATCH, Artifacts, CacheName, Placement, ProjectId

READ = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True
)
RUN = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=True
)
CANCEL = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=True
)
DRAIN = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=True
)
REVOKE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=True
)
INSTALL = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=True
)
SAVE = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True
)

JobId = Annotated[str, Field(description="job_id of the job, from the tool that sent it or from jobs_list")]
WorkflowId = Annotated[str, Field(description="id of the workflow, from workflows_run or workflows_list")]
OutputName = Annotated[str, Field(description="Name of the file, from the outputs of the task")]
Artifact = Annotated[Artifacts | None, Field(description=ARTIFACTS)]
Patch = Annotated[bool, Field(description=PATCH)]
Cache = Annotated[CacheName | None, Field(description=CACHE)]
Place = Annotated[
    Placement | None, Field(description="Which machines may take the work, and what it reserves on them")
]
Image = Annotated[
    str | None,
    Field(
        description="Container image to run in, on a machine with Docker. Default: the machine itself. "
        "A key or a machine can accept only commands with an image"
    ),
]
Shell = Annotated[Literal["sh", "cmd"], Field(description="cmd runs only on Windows machines")]
Env = Annotated[dict[str, str] | None, Field(description="Environment variables of the command")]
Wait = Annotated[int, Field(ge=0, le=45, description="Seconds to wait for the end before answering")]
RequestKey = Annotated[
    str | None,
    Field(
        min_length=1,
        max_length=200,
        description="A name you choose for this work. After an error, the same call with the same key finds the "
        "first run and never runs it twice. To run it again on purpose, use a new key",
    ),
]
Timeout = Annotated[int, Field(ge=1, description="Seconds after which each task is killed")]
TaskId = Annotated[int, Field(ge=0, description="task_id of the task, from the tasks of its job")]
Folder = Annotated[
    str | None,
    Field(
        description="Folder to start in. The local server takes any folder you can read: an absolute path, "
        "`~` or a path relative to where the server runs. With SYNAPSE_MCP_PROJECTS set, only inside those "
        "folders, and `.` is the first one. Only new and changed files travel, without secrets. The hosted "
        "server cannot read your computer: use project"
    ),
]
Project = Annotated[
    ProjectId | None,
    Field(description="Folder sent before: the project of an earlier answer or of `synapsecloud-mcp push`"),
]
Repository = Annotated[
    str | None,
    Field(
        description="Code pushed to Git to start in, in place of folder or project: owner/name on GitHub, or an "
        "https or ssh address with no credentials in it. Each machine fetches it with its own Git and its "
        "own access, or with those of the image only, without history or submodules, and deletes the copy at the end. The machine, or the "
        "image, needs git"
    ),
]
Ref = Annotated[
    str | None,
    Field(
        description="Branch, tag or full commit hash of repository. Default: the default branch. Parts and "
        "stages fetch on their own: give a commit hash when all must see the same code"
    ),
]
WaitForNode = Annotated[
    bool, Field(description="Queue the work even if no connected machine can run it. Otherwise it is refused")
]

ERRORS_SHOWN = 3
RUNNING_SHOWN = 3
PENDING_SHOWN = 3
TAIL_BYTES = 2 << 10
ERROR_BYTES = 4 << 10


async def with_errors(cluster: Cluster, job: dict[str, Any]) -> dict[str, Any]:
    """Adds the errors of the first tasks that failed, so that nobody has to read whole logs."""
    if not job["finished"] or "log" in job:
        return job

    failed = [task for task in job["tasks"] if task["status"] == "failed" and task.get("log")]

    errors = [
        {"task_id": task["task_id"], "text": chunk["text"]}
        for task in failed[:ERRORS_SHOWN]
        if (chunk := await cluster.log(job["job_id"], task["task_id"], max_bytes=ERROR_BYTES, errors=True))
    ]

    return {**job, "errors": errors} if errors else job


async def with_times(cluster: Cluster, job: dict[str, Any]) -> dict[str, Any]:
    """Adds when the job was created, started and finished."""
    return {**job, **await cluster.times(job["job_id"])}


async def with_stage_times(cluster: Cluster, workflow: dict[str, Any]) -> dict[str, Any]:
    """Adds to each stage that was started when its job was created, started and finished."""
    for stage in workflow["stages"]:
        if stage.get("job_id"):
            stage.update(await cluster.times(stage["job_id"]))

    return workflow


async def with_waits(cluster: Cluster, job: dict[str, Any]) -> dict[str, Any]:
    """Adds what the first tasks that are pending wait for."""
    pending = [task for task in job["tasks"] if task["status"] == "pending"]

    for task in pending[:PENDING_SHOWN]:
        try:
            detail = await cluster.task(task["task_id"])

        except SynapseError:
            continue

        if detail.get("status", "pending") == "pending":
            task["waits_for"] = detail.get("held") or _lacks(detail)

    return job


def _lacks(detail: Mapping[str, Any]) -> str:
    nodes = detail.get("nodes")

    if not nodes:
        return "a machine: none is connected"

    free = "nothing: it takes the task when it next asks for work"

    return "; ".join(f"{node['node']}: {', '.join(node['lacks']) or free}" for node in nodes)


async def with_running(cluster: Cluster, job: dict[str, Any]) -> dict[str, Any]:
    """Adds the machine, the time and the last lines of the log of the first tasks that run."""
    running = [task for task in job["tasks"] if task["status"] == "running"]

    for task in running[:RUNNING_SHOWN]:
        detail = await cluster.task(task["task_id"])
        task["agent"] = detail.get("agent")
        started = [event["at_ms"] for event in detail.get("events", []) if event["kind"] == "started"]

        if started:
            task["elapsed_ms"] = max(0, int(time.time() * 1000) - started[-1])

        if task.get("log"):
            chunk = await cluster.log(job["job_id"], task["task_id"], max_bytes=TAIL_BYTES)
            task["log_tail"] = chunk["text"]

    return job
