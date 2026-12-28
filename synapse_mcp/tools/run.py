import base64
import binascii
from collections.abc import Mapping
from typing import Annotated, Any

import anyio
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from pydantic import Field

from synapse_mcp.client import MAX_FILE
from synapse_mcp.cluster import Cluster
from synapse_mcp.errors import SynapseError
from synapse_mcp.files import Files
from synapse_mcp.models import Command, InputFile, Module, Source, Stage
from synapse_mcp.repository import check_source
from synapse_mcp.testing import Runner
from synapse_mcp.tools import tool
from synapse_mcp.tools.common import (
    CANCEL,
    RUN,
    Artifact,
    Cache,
    Env,
    Folder,
    Image,
    JobId,
    Patch,
    Place,
    Project,
    Ref,
    Repository,
    RequestKey,
    Shell,
    Timeout,
    Wait,
    WaitForNode,
    WorkflowId,
    with_times,
)
from synapse_mcp.types import SentProject, Translation


def register(server: MCPServer, cluster: Cluster, files: Files) -> None:
    @tool(server, "Run a command", RUN)
    async def jobs_run(
        context: Context,
        command: Annotated[Command, Field(description="What to run. Join several with &&")],
        folder: Folder = None,
        project: Project = None,
        repository: Repository = None,
        ref: Ref = None,
        artifacts: Artifact = None,
        return_patch: Patch = False,
        cache: Cache = None,
        placement: Place = None,
        image: Image = None,
        shell: Shell = "sh",
        env: Env = None,
        timeout_secs: Timeout = 3600,
        wait_secs: Wait = 0,
        wait_for_node: WaitForNode = False,
        request_key: RequestKey = None,
    ) -> dict[str, Any]:
        """Run a shell command, or a command in a container, on one machine.

        It runs once, without a sandbox, in a temporary copy of the project or repository, or in an empty
        directory. Returns the job at once: follow it with jobs_get. With wait_secs, a job that ended has the
        end of its log, or its errors when it failed. `sent` names the project of the folder and the files
        left out.

        Reserve what the command needs in placement: memory_mb, cpus and disk_mb. Without them nothing is
        reserved, and heavy commands can share a machine that cannot hold them all.
        """
        check_source(repository, ref, folder or project, return_patch)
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
                repository=repository,
                ref=ref,
                artifacts=artifacts or (),
                return_patch=return_patch,
                cache=cache,
                request_key=request_key,
                wait=wait_secs,
                progress=context.report_progress,
            ),
        )

    @tool(server, "Run tests in parallel", RUN)
    async def jobs_test(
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
        folder: Folder = None,
        project: Project = None,
        repository: Repository = None,
        ref: Ref = None,
        artifacts: Artifact = None,
        cache: Cache = None,
        placement: Place = None,
        image: Image = None,
        env: Env = None,
        timeout_secs: Timeout = 3600,
        wait_secs: Wait = 0,
        wait_for_node: WaitForNode = False,
        request_key: RequestKey = None,
    ) -> dict[str, Any]:
        """Run a test suite in parallel, split over the machines, and join the results.

        Each part runs without a sandbox, in its own copy of the project or repository. Returns the job at
        once: follow it with jobs_results, which gives the counts and the failures of all the parts.
        """
        check_source(repository, ref, folder or project, False)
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
                repository=repository,
                ref=ref,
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
    async def jobs_wasm(
        context: Context,
        module: Annotated[
            Module, Field(description="A wasm32-wasip1 module: give one of base64, path or sha")
        ],
        inputs: Annotated[list[InputFile] | None, Field(description="Files the module reads in /in")] = None,
        args: Annotated[list[str] | None, Field(description="Arguments. Default: /in /out")] = None,
        batch_size: Annotated[
            int | None, Field(ge=1, description="Inputs per task, to spread them over machines. Default: all")
        ] = None,
        validate_results: Annotated[
            bool, Field(description="Run each task on two machines and compare the results")
        ] = False,
        placement: Place = None,
        timeout_secs: Timeout = 300,
        wait_secs: Wait = 0,
        wait_for_node: WaitForNode = False,
        request_key: RequestKey = None,
    ) -> dict[str, Any]:
        """Run a WebAssembly module on input files, in a sandbox without network.

        The module reads /in and writes /out. Returns the job at once: follow it with jobs_get. Its tasks list
        their output files: read them with tasks_output.
        """
        items = inputs or []

        if len({item.name for item in items}) != len(items):
            raise SynapseError("two inputs have the same name")

        contents = {item.name: await read_source(files, item, f"input {item.name}") for item in items}
        content = module.sha or await read_source(files, module, "module")

        job = await cluster.submit(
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

        return await with_times(cluster, dict(job))

    @tool(server, "Run a workflow", RUN)
    async def workflows_run(
        context: Context,
        stages: Annotated[list[Stage], Field(min_length=1, description="The commands and what each needs")],
        folder: Folder = None,
        project: Project = None,
        repository: Repository = None,
        ref: Ref = None,
        wait_secs: Wait = 0,
        wait_for_node: WaitForNode = False,
        request_key: RequestKey = None,
    ) -> dict[str, Any]:
        """Run commands as stages that depend on each other, on one or more machines.

        Each stage runs without a sandbox, in a new copy of the project or repository, or in an empty
        directory. It gets the files of an earlier one with files_from. Returns the workflow at once: follow
        it with workflows_get. Once a stage starts, its job_id gives its tasks and logs.
        """
        check_source(repository, ref, folder or project, any(stage.return_patch for stage in stages))
        sent = await send_folder(cluster, files, folder, project)

        return with_sent(
            sent,
            await cluster.run_workflow(
                stages,
                wait_for_node=wait_for_node,
                project=sent["project"] if sent else project,
                repository=repository,
                ref=ref,
                request_key=request_key,
                wait=wait_secs,
                progress=context.report_progress,
            ),
        )

    @tool(server, "Import a pipeline", RUN)
    async def workflows_import(
        context: Context,
        pipeline: Annotated[
            Source,
            Field(
                description="The pipeline file: Synapse YAML, GitHub Actions or Jenkinsfile. Give text or path"
            ),
        ],
        repository: Annotated[
            str | None, Field(description="Repository of the code, as owner/name or a git URL")
        ] = None,
        ref: Annotated[str | None, Field(description="Branch, tag or commit of the repository")] = None,
        inputs: Annotated[
            dict[str, str] | None, Field(description="Inputs of workflow_dispatch or parameters of Jenkins")
        ] = None,
        approved: Annotated[
            bool,
            Field(description="true only after the user saw the preview and said yes. false runs nothing"),
        ] = False,
        wait_secs: Wait = 0,
        wait_for_node: WaitForNode = False,
        request_key: RequestKey = None,
    ) -> dict[str, Any]:
        """Run a pipeline of GitHub Actions, Jenkins or Synapse as a workflow, after a preview.

        Without approved it returns the stages with what each needs, the gaps (what will not work as in the
        original), the changes, the sources (code of other people that the machines download and run), the
        parameters and whether it needs the code (checkout). Show all of it to the user. With approved it
        runs the stages without a sandbox and returns the workflow: follow it with workflows_get.
        """
        content = await read_source(files, pipeline, "pipeline")

        try:
            text = content.decode()

        except UnicodeDecodeError:
            raise SynapseError("pipeline: not UTF-8 text") from None

        translation = await cluster.translate_workflow(text, repository=repository, ref=ref, inputs=inputs)

        if not approved:
            return preview(translation)

        workflow = await cluster.run_translation(
            translation,
            wait_for_node=wait_for_node,
            request_key=request_key,
            wait=wait_secs,
            progress=context.report_progress,
        )
        warnings = {key: value for key, value in preview(translation).items() if key in ("gaps", "sources")}

        return {**workflow, **{key: value for key, value in warnings.items() if value}}

    @tool(server, "Cancel a job", CANCEL)
    async def jobs_cancel(job_id: JobId) -> dict[str, Any]:
        """Stop a job: kill what runs and start nothing else. For a stage, cancel its workflow."""
        return dict(await cluster.cancel(job_id))

    @tool(server, "Cancel a workflow", CANCEL)
    async def workflows_cancel(workflow_id: WorkflowId) -> dict[str, Any]:
        """Stop a workflow: kill what runs and start nothing else."""
        return dict(await cluster.cancel_workflow(workflow_id))

    @tool(server, "Delete the files of a job", CANCEL)
    async def jobs_free(job_id: JobId) -> dict[str, Any]:
        """Delete the output files of a finished job, to free storage. Its logs and history stay.

        It cannot be undone: read or save what the user needs first, and ask before. Refused while the job
        runs, or while a later stage still has to read its files.
        """
        return {"job_id": job_id, **await cluster.free(job_id)}

    @tool(server, "Delete the files of a workflow", CANCEL)
    async def workflows_free(workflow_id: WorkflowId) -> dict[str, Any]:
        """Delete the output files of all the stages of a finished workflow, to free storage. Logs stay.

        It cannot be undone: read or save what the user needs first, and ask before. Refused while the
        workflow runs.
        """
        return {"workflow_id": workflow_id, **await cluster.free_workflow(workflow_id)}


def preview(translation: Translation) -> dict[str, Any]:
    """What a person needs to decide, without the commands."""
    notes = translation["notes"]

    return {
        "started": False,
        "format": translation["format"],
        "stages": [
            {"name": stage["name"], "needs": stage.get("needs", [])} for stage in translation["stages"]
        ],
        "gaps": [note["message"] for note in notes if note["level"] == "gap"],
        "changes": [note["message"] for note in notes if note["level"] == "change"],
        "sources": translation["sources"],
        "parameters": translation["parameters"],
        "checkout": translation["checkout"],
    }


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
