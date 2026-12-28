import re
from collections.abc import Sequence
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from synapse_mcp.errors import SynapseError

FUEL = 2**63 - 1

Name = Annotated[str, StringConstraints(min_length=1, max_length=255)]
Command = Annotated[str, StringConstraints(pattern=r"\S")]
StageName = Annotated[str, StringConstraints(max_length=100, pattern=r"^[A-Za-z0-9_-]+$")]
ProjectId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Artifacts = Annotated[list[Name], Field(max_length=64)]

ToolName = Literal[
    "cargo", "cmake", "dotnet", "gcc", "git", "go", "java", "make", "maven", "node", "php", "python", "ruby"
]

ARTIFACTS = (
    "Files to bring back, also when the command fails, such as dist/*.whl or reports/**/*.xml. "
    "* stays in one folder and ** does not"
)
CacheName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9]([A-Za-z0-9._-]{0,62}[A-Za-z0-9])?$")]
CACHE = (
    "Name of a folder that stays on each machine between runs, so dependencies are not downloaded again. "
    "Its path is in SYNAPSE_CACHE. pip, uv, npm, Yarn and Go use it alone; for Cargo set CARGO_HOME inside it"
)
PATCH = "Bring back what the command changed in the project, as the output changes.patch for git apply"


class Placement(BaseModel):
    """Which machines may take the work and how much of them it needs."""

    model_config = ConfigDict(extra="forbid")

    runs_on: list[str] = Field(
        default=[],
        description="Labels the machine must have: linux, macos, windows, docker, node:<name> or its own",
    )
    requires: list[ToolName] = Field(
        default=[], description="Tools the machine must have, such as go. nodes_list shows what each one has"
    )
    avoid: list[str] = Field(default=[], description="Labels the machine must not have, such as on-battery")
    tolerates: list[str] = Field(default=[], description="Taints of a machine that the work accepts")
    memory_mb: int = Field(default=0, ge=0, description="Memory to reserve. 0 reserves none")
    cpus: float = Field(default=0, ge=0, le=4096, description="CPUs to reserve, such as 0.5. 0 reserves none")
    disk_mb: int = Field(
        default=0,
        ge=0,
        description="Free disk the machine must have when the command starts, in MB. 0 asks for none. "
        "A server of an earlier version ignores it",
    )
    retries: int | None = Field(
        default=None,
        ge=0,
        le=10,
        description="Attempts after the first. Ask only when the work can safely run twice",
    )

    def fields(self) -> dict[str, Any]:
        content: dict[str, Any] = {"runs_on": self.runs_on, "avoid": self.avoid, "tolerates": self.tolerates}

        if self.requires:
            content["requires"] = self.requires

        if self.cpus:
            content["cpu_millis"] = round(self.cpus * 1000)

        if self.disk_mb:
            content["disk_mb"] = self.disk_mb

        if self.retries is not None:
            content["retries"] = self.retries

        return content


class Stage(Placement):
    """One job of a workflow."""

    name: StageName = Field(description="Unique in the workflow. Letters, digits, - and _")
    command: Command = Field(description="Shell command. Join several with &&")
    needs: list[str] = Field(default=[], description="Names of the stages that must end first")
    when: Literal["success", "failure", "always"] = Field(
        default="success",
        description="Result of the needed stages that lets this one run",
    )
    optional: bool = Field(default=False, description="A failure counts as a success for the workflow")
    shards: int = Field(
        default=1,
        ge=1,
        le=1000,
        description="Copies of the stage. Each gets SYNAPSE_SHARD, from 1, and SYNAPSE_SHARDS",
    )
    image: str | None = Field(
        default=None,
        description="Container image. Needs a machine with Docker. A key or a machine can accept only stages with one",
    )
    shell: Literal["sh", "cmd"] = Field(default="sh", description="cmd runs only on Windows machines")
    env: dict[str, str] = Field(default={}, description="Environment variables of the command")
    timeout_secs: int = Field(default=3600, ge=1, description="The stage is killed after this time")
    artifacts: Artifacts = Field(default=[], description=ARTIFACTS)
    return_patch: bool = Field(default=False, description=PATCH)
    cache: CacheName | None = Field(default=None, description=CACHE)
    files_from: list[str] = Field(
        default=[],
        description="Stages among needs whose artifacts this one finds in needs/<stage>/<shard>/, from shard 1",
    )

    def payload(self) -> dict[str, Any]:
        return {
            **self.fields(),
            **command_fields(self.command, self.image, self.shell, self.env),
            "name": self.name,
            "needs": self.needs,
            "when": self.when,
            "optional": self.optional,
            "shards": self.shards,
            "memory_mb": self.memory_mb,
            "timeout_secs": self.timeout_secs,
            **file_fields(None, self.artifacts, self.return_patch, self.cache),
            **({"files_from": self.files_from} if self.files_from else {}),
        }


class Source(BaseModel):
    """Bytes sent as text, as base64 or as a file of the directory of this server, when it has one."""

    model_config = ConfigDict(extra="forbid")

    text: str | None = None
    base64: str | None = None
    path: str | None = Field(
        default=None, description="Path inside the SYNAPSE_MCP_FILES directory. The hosted server has none"
    )


class InputFile(Source):
    name: Name = Field(description="Name of the file in /in")

    @field_validator("name")
    @classmethod
    def plain(cls, value: str) -> str:
        if value in (".", "..") or re.search(r"[/\\:\0]", value):
            raise ValueError("a name cannot have folders")

        return value


class Module(Source):
    sha: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{64}$",
        description="Hash of a module sent before, from an earlier answer",
    )


def command_fields(command: str, image: str | None, shell: str, env: dict[str, str]) -> dict[str, Any]:
    if image and shell != "sh":
        raise SynapseError("a command in an image always runs in sh")

    content: dict[str, Any] = {"command": command, "env": env}

    if image:
        content["image"] = image

    if shell != "sh":
        content["shell"] = shell

    return content


def file_fields(
    project: str | None, artifacts: Sequence[str] = (), patch: bool = False, cache: str | None = None
) -> dict[str, Any]:
    fields = {"project": project, "artifacts": list(artifacts), "patch": patch, "cache": cache}

    return {key: value for key, value in fields.items() if value}


def command_labels(labels: list[str], image: str | None, shell: str) -> list[str]:
    wanted = set(labels)

    if image:
        wanted.add("docker")

    if shell == "cmd":
        wanted.add("windows")

    return sorted(wanted)
