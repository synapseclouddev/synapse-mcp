import base64
import binascii
from collections.abc import Mapping
from typing import Annotated, Any, Literal

import anyio
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from pydantic import Field

from synapse_mcp.client import MAX_FILE
from synapse_mcp.cluster import Cluster
from synapse_mcp.errors import SynapseError
from synapse_mcp.files import Files
from synapse_mcp.models import (
    ARTIFACTS,
    CACHE,
    PATCH,
    Artifacts,
    CacheName,
    Command,
    InputFile,
    Module,
    Placement,
    Source,
    Stage,
)
from synapse_mcp.testing import Runner
from synapse_mcp.tools import tool
from synapse_mcp.tools.common import (
    CANCEL,
    IMAGE,
    RUN,
    Containers,
    Folder,
    Project,
    RequestKey,
    Timeout,
    Wait,
    WaitForNode,
)
from synapse_mcp.types import SentProject


def register(server: MCPServer, cluster: Cluster, files: Files, containers: Containers) -> None:
    @tool(server, "Run a command", RUN)
    async def run_command(
        context: Context,
        command: Command,
        placement: Placement | None = None,
        image: Annotated[str | None, Field(description=IMAGE)] = None,
        shell: Annotated[Literal["sh", "cmd"], Field(description="cmd runs only on Windows machines")] = "sh",
        env: Annotated[dict[str, str] | None, Field(description="Environment variables")] = None,
        folder: Folder = None,
        project: Project = None,
        artifacts: Annotated[Artifacts | None, Field(description=ARTIFACTS)] = None,
        return_patch: Annotated[bool, Field(description=PATCH)] = False,
        cache: Annotated[CacheName | None, Field(description=CACHE)] = None,
        timeout_secs: Timeout = 3600,
        wait_for_node: WaitForNode = False,
        request_key: RequestKey = None,
        wait_secs: Wait = 0,
    ) -> dict[str, Any]:
        """Run a command in a container, or directly where the user allowed it, on one machine of the cluster.

        It runs once, in a temporary copy of the project folder or in an empty directory.
        Returns the job at once: follow it with get_job. For a short command give wait_secs, and the answer
        has the end of the log, or its errors when it failed. The files it brings back are in the outputs of
        its task. When a folder is sent, `sent` names its project and the files left out.
        """
        image = await containers.choose(cluster, image, shell)
        sent = await send_folder(cluster, files, folder, project)

        return with_sent(
            sent,
            await cluster.run(
                command,
                image=image,
                shell=shell,
                env=env,
                placement=placement,
                timeout_secs=timeout_secs,
                wait_for_node=wait_for_node,
                project=sent["project"] if sent else project,
                artifacts=artifacts or (),
                return_patch=return_patch,
                cache=cache,
                request_key=request_key,
                wait=wait_secs,
                progress=context.report_progress,
            ),
        )

    @tool(server, "Run tests in parallel", RUN)
    async def run_tests(
        context: Context,
        runner: Annotated[
            Runner,
            Field(
                description="pytest splits by file; nextest, jest and vitest split themselves. custom runs your "
                "command, which reads SYNAPSE_SHARD, from 1, and SYNAPSE_SHARDS, and may write a JUnit report to "
                "synapse-report.xml"
            ),
        ] = "pytest",
        command: Annotated[
            Command | None,
            Field(description="How to start the runner, such as `uv run pytest -q`. Its options are added"),
        ] = None,
        setup: Annotated[
            Command | None, Field(description="Runs first in each part, such as `pip install -e .[test]`")
        ] = None,
        paths: Annotated[
            list[str] | None, Field(description="pytest only: files and folders to test. Default: all")
        ] = None,
        parts: Annotated[
            int | None, Field(ge=1, le=100, description="Default: one for each machine that can take one")
        ] = None,
        placement: Placement | None = None,
        image: Annotated[str | None, Field(description=IMAGE)] = None,
        env: Annotated[dict[str, str] | None, Field(description="Environment variables")] = None,
        folder: Folder = None,
        project: Project = None,
        artifacts: Annotated[Artifacts | None, Field(description=ARTIFACTS)] = None,
        cache: Annotated[CacheName | None, Field(description=CACHE)] = None,
        timeout_secs: Timeout = 3600,
        wait_for_node: WaitForNode = False,
        request_key: RequestKey = None,
        wait_secs: Wait = 0,
    ) -> dict[str, Any]:
        """Split a test suite over the machines of the cluster and join the results.

        Each part starts in its own copy of the project folder, in a container of `image`. Returns the job at once:
        follow it with get_test_results, which gives the counts and the failures of all the parts.
        """
        image = await containers.choose(cluster, image)
        sent = await send_folder(cluster, files, folder, project)

        return with_sent(
            sent,
            await cluster.run_tests(
                runner,
                command=command,
                setup=setup,
                paths=paths or (),
                parts=parts,
                project=sent["project"] if sent else project,
                image=image,
                env=env,
                placement=placement,
                artifacts=artifacts or (),
                cache=cache,
                timeout_secs=timeout_secs,
                wait_for_node=wait_for_node,
                request_key=request_key,
                wait=wait_secs,
                progress=context.report_progress,
            ),
        )

    @tool(server, "Run a WebAssembly module", RUN)
    async def run_wasm(
        context: Context,
        module: Annotated[
            Module, Field(description="A wasm32-wasip1 module: give one of base64, path or sha")
        ],
        inputs: Annotated[list[InputFile] | None, Field(description="Files the module reads in /in")] = None,
        args: Annotated[list[str] | None, Field(description="Arguments. Default: /in /out")] = None,
        batch_size: Annotated[
            int | None, Field(ge=1, description="Inputs per task, to spread them over machines. Default: all")
        ] = None,
        placement: Placement | None = None,
        timeout_secs: Timeout = 300,
        validate_results: Annotated[
            bool, Field(description="Run each task on two machines and compare the results")
        ] = False,
        wait_for_node: WaitForNode = False,
        request_key: RequestKey = None,
        wait_secs: Wait = 0,
    ) -> dict[str, Any]:
        """Run a WebAssembly module on input files, in a sandbox without network.

        The module reads /in and writes /out. Returns the job, whose tasks list their output files. Read
        them with get_task_output.
        """
        items = inputs or []

        if len({item.name for item in items}) != len(items):
            raise SynapseError("two inputs have the same name")

        contents = {item.name: await read_source(files, item, f"input {item.name}") for item in items}
        content = module.sha or await read_source(files, module, "module")

        return dict(
            await cluster.submit(
                content,
                contents,
                args=["/in", "/out"] if args is None else args,
                batch_size=batch_size,
                placement=placement,
                timeout_secs=timeout_secs,
                validate=validate_results,
                wait_for_node=wait_for_node,
                request_key=request_key,
                wait=wait_secs,
                progress=context.report_progress,
            )
        )

    @tool(server, "Run a workflow", RUN)
    async def run_workflow(
        context: Context,
        stages: Annotated[list[Stage], Field(min_length=1)],
        folder: Folder = None,
        project: Project = None,
        wait_for_node: WaitForNode = False,
        request_key: RequestKey = None,
        wait_secs: Wait = 0,
    ) -> dict[str, Any]:
        """Run commands in containers as stages that depend on each other. Each stage names its image.

        Each stage starts in a new copy of the project folder, or in an empty directory, maybe on another
        machine. A stage gets the files of an earlier one with files_from. Returns the workflow. Once a stage
        starts, its job_id gives its tasks and logs.
        """
        images = [await containers.choose(cluster, stage.image, stage.shell) for stage in stages]
        placed = [
            stage.model_copy(update={"image": image}) for stage, image in zip(stages, images, strict=True)
        ]
        sent = await send_folder(cluster, files, folder, project)

        return with_sent(
            sent,
            await cluster.run_workflow(
                placed,
                wait_for_node=wait_for_node,
                project=sent["project"] if sent else project,
                request_key=request_key,
                wait=wait_secs,
                progress=context.report_progress,
            ),
        )

    @tool(server, "Cancel a job", CANCEL)
    async def cancel_job(job_id: str) -> dict[str, Any]:
        """Stop a job sent with run_command or run_wasm: kill what runs and start nothing else."""
        return dict(await cluster.cancel(job_id))

    @tool(server, "Cancel a workflow", CANCEL)
    async def cancel_workflow(workflow_id: str) -> dict[str, Any]:
        """Stop a workflow: kill its running commands and start nothing else."""
        return dict(await cluster.cancel_workflow(workflow_id))


async def send_folder(
    cluster: Cluster, files: Files, folder: str | None, project: str | None
) -> SentProject | None:
    if folder is None:
        return None

    if project is not None:
        raise SynapseError("give folder or project, not both")

    return await cluster.send_project(files.folder(folder))


def with_sent(sent: SentProject | None, answer: Mapping[str, Any]) -> dict[str, Any]:
    return {**answer, "sent": sent} if sent else dict(answer)


async def read_source(files: Files, source: Source, what: str) -> bytes:
    given = [value for value in (source.text, source.base64, source.path) if value is not None]

    if len(given) != 1:
        raise SynapseError(f"{what}: give one of text, base64 or path")

    if source.path is not None:
        return await anyio.to_thread.run_sync(files.read, source.path, MAX_FILE)

    if source.text is not None:
        return source.text.encode()

    try:
        return base64.b64decode(given[0], validate=True)

    except binascii.Error:
        raise SynapseError(f"{what}: bad base64") from None
