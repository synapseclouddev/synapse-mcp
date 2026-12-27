from typing import Annotated, Any, NamedTuple

from mcp_types import ToolAnnotations
from pydantic import Field

from synapse_mcp.cluster import Cluster
from synapse_mcp.errors import SynapseError
from synapse_mcp.models import ProjectId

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
SAVE = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True
)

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
Timeout = Annotated[int, Field(ge=1, description="The task is killed after this time")]
TaskId = Annotated[int, Field(ge=0)]
Folder = Annotated[
    str | None,
    Field(
        description="Project folder of this computer to start in, inside SYNAPSE_MCP_PROJECTS. `.` is the first "
        "one. Only new and changed files travel, without secrets. The hosted server cannot read it: use project"
    ),
]
Project = Annotated[
    ProjectId | None,
    Field(description="Folder sent before: the project of an earlier answer or of `synapsecloud-mcp push`"),
]
WaitForNode = Annotated[
    bool, Field(description="Queue the work even if no connected machine can run it. Otherwise it is refused")
]

IMAGE = "Container image with the tools of the work, such as python:3.13. Commands run only in a container \
unless the user allowed otherwise"
NO_IMAGE = "commands run only in a container here: name an image with the tools of the work, such as \
python:3.13. Only the person who set up this server, or the owner who made its key, can allow others"

ERRORS_SHOWN = 3
ERROR_BYTES = 4 << 10


class Containers(NamedTuple):
    """Where commands may run. The assistant cannot change it."""

    default: str | None = None
    outside: bool = False

    async def choose(self, cluster: Cluster, image: str | None, shell: str = "sh") -> str | None:
        """The image of a command, or nothing when it may run outside a container and names none."""
        chosen = image or (self.default if shell == "sh" else None)

        if chosen or self.outside or await cluster.runs_outside_containers():
            return chosen

        raise SynapseError(NO_IMAGE)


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
