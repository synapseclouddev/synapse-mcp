import base64
from typing import Annotated, Any, Literal

import anyio
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from pydantic import Field

from synapse_mcp.cluster import Cluster
from synapse_mcp.errors import SynapseError
from synapse_mcp.files import Files
from synapse_mcp.tools import tool
from synapse_mcp.tools.common import (
    READ,
    SAVE,
    JobId,
    OutputName,
    TaskId,
    Wait,
    WorkflowId,
    with_errors,
    with_running,
    with_stage_times,
    with_times,
    with_waits,
)

HIDDEN = ("history", "reputation")
DOWNLOADS = 4
SHOWN = 32 << 10


def _shown(node: dict[str, Any]) -> dict[str, Any]:
    shown = {key: value for key, value in node.items() if key not in HIDDEN}

    if "installs" not in shown:
        return shown

    latest = {one["tool"]: one for one in sorted(shown["installs"], key=lambda one: one["requested_ms"])}
    found = {tool["name"] for tool in shown.get("tools", [])}

    installs = [
        {key: value for key, value in one.items() if key != "requested_by"}
        for tool, one in latest.items()
        if one["state"] != "failed" or tool not in found
    ]

    return {**shown, "installs": installs}


def register(server: MCPServer, cluster: Cluster) -> None:
    @tool(server, "List machines", READ)
    async def nodes_list() -> dict[str, Any]:
        """List the machines of the cluster with their system, labels, tools, memory, state and current use.

        `installs` has the state and log of the latest install of each tool asked with nodes_install.

        Commands run only where shell is true, and in containers only where the label docker is. A drained machine takes no new work.
        """
        nodes = await cluster.nodes()

        return {"nodes": [_shown(dict(node)) for node in nodes]}

    @tool(server, "Read a job", READ)
    async def jobs_get(context: Context, job_id: JobId, wait_secs: Wait = 0) -> dict[str, Any]:
        """Read the state of a job and of each of its tasks, with their outcome and output files.

        `created_ms`, `started_ms` and `finished_ms` time the job. When it failed, `errors` has the lines
        around the errors of the first tasks that failed. While tasks run, the first ones carry their machine
        in `agent`, `elapsed_ms` and the end of the log in `log_tail`. The first pending ones say in
        `waits_for` what each machine lacks to take them.
        """
        job = await cluster.job(job_id, wait=wait_secs, progress=context.report_progress)

        detail = await with_running(cluster, await with_times(cluster, dict(job)))
        detail = await with_waits(cluster, detail)

        return await with_errors(cluster, detail)

    @tool(server, "List jobs", READ)
    async def jobs_list(
        status: Annotated[
            Literal["running", "queued", "done", "failed"] | None, Field(description="Default: any state")
        ] = None,
        search: Annotated[str | None, Field(description="Part of the job id")] = None,
        node: Annotated[str | None, Field(description="Name of a machine that ran a task of the job")] = None,
        application: Annotated[
            str | None,
            Field(description="Name of the application that sent the job. With its key, always its own"),
        ] = None,
        limit: Annotated[int, Field(ge=1, le=100, description="Jobs in one page")] = 20,
        cursor: Annotated[str | None, Field(description="next_cursor of the page before")] = None,
    ) -> dict[str, Any]:
        """List the jobs that the server still holds, newest first."""
        page = await cluster.jobs(
            status=status, search=search, node=node, application=application, limit=limit, cursor=cursor
        )

        return dict(page)

    @tool(server, "Read a task", READ)
    async def tasks_get(task_id: TaskId) -> dict[str, Any]:
        """Read one task with its events and, while it waits, what each machine lacks to run it."""
        return dict(await cluster.task(task_id))

    @tool(server, "Read the log of a task", READ)
    async def tasks_log(
        job_id: JobId,
        task_id: TaskId,
        max_bytes: Annotated[int, Field(ge=1, le=128 << 10, description="Most bytes to return")] = 16 << 10,
        before: Annotated[
            int | None, Field(ge=0, description="start of a later part, to read what precedes it")
        ] = None,
        start: Annotated[
            int | None, Field(ge=0, description="end of the last answer, to read only what came after it")
        ] = None,
        errors_only: Annotated[
            bool, Field(description="Only the lines around errors, and the last ones")
        ] = False,
        wait_secs: Annotated[
            int, Field(ge=0, le=25, description="With start, seconds to wait for new output")
        ] = 0,
    ) -> dict[str, Any]:
        """Read the last lines of the output of a command, also while it runs.

        For a failure use errors_only first. To follow a command, pass the `end` of each answer as start: when
        `end` is less than `total`, there is more to read.
        """
        chunk = await cluster.log(
            job_id,
            task_id,
            max_bytes=max_bytes,
            before=before,
            start=start,
            errors=errors_only,
            wait=wait_secs,
        )

        return dict(chunk)

    @tool(server, "Read test results", READ)
    async def jobs_results(context: Context, job_id: JobId, wait_secs: Wait = 0) -> dict[str, Any]:
        """Read the joined reports of a job of jobs_test: counts, and the failures with the task of each.

        While parts still run, `results` covers those that ended. A part in parts_without_report failed before
        its tests ended: read its log with tasks_log and errors_only.
        """
        return dict(await cluster.test_results(job_id, wait=wait_secs, progress=context.report_progress))

    @tool(server, "Read an output file", READ)
    async def tasks_output(
        task_id: TaskId,
        name: OutputName,
        max_bytes: Annotated[
            int, Field(ge=1, le=1 << 20, description="A larger file is refused: raise this, up to 1 MiB")
        ] = SHOWN,
    ) -> dict[str, Any]:
        """Read one output file of a task, as text or, when it is not UTF-8, as base64."""
        content = await cluster.output(task_id, name, max_bytes=max_bytes)
        answer = {"task_id": task_id, "name": name, "size": len(content)}

        try:
            return {**answer, "encoding": "text", "content": content.decode()}

        except UnicodeDecodeError:
            return {**answer, "encoding": "base64", "content": base64.b64encode(content).decode()}

    @tool(server, "Read a workflow", READ)
    async def workflows_get(context: Context, workflow_id: WorkflowId, wait_secs: Wait = 0) -> dict[str, Any]:
        """Read the state of a workflow and of each stage, with the reason it waits or failed, and when it ran.

        For the errors of a stage that failed, call jobs_get with its job_id.
        """
        workflow = await cluster.workflow(workflow_id, wait=wait_secs, progress=context.report_progress)

        return await with_stage_times(cluster, dict(workflow))

    @tool(server, "List workflows", READ)
    async def workflows_list() -> dict[str, Any]:
        """List the most recent workflows, newest first."""
        return {"workflows": await cluster.workflows()}


def register_saving(server: MCPServer, cluster: Cluster, files: Files) -> None:
    @tool(server, "Save an output file", SAVE)
    async def tasks_save(
        task_id: TaskId,
        name: OutputName,
        path: Annotated[str, Field(description="New file inside the SYNAPSE_MCP_FILES directory")],
    ) -> dict[str, Any]:
        """Save one output file of a task on the machine of this MCP server. It never replaces a file."""
        content = await cluster.output(task_id, name)
        saved = await anyio.to_thread.run_sync(files.write, path, content)

        return {"task_id": task_id, "name": name, "size": len(content), "path": str(saved)}

    @tool(server, "Save the files of a job", SAVE)
    async def jobs_save(
        job_id: JobId,
        path: Annotated[str, Field(description="New folder inside the SYNAPSE_MCP_FILES directory")],
        wait_secs: Wait = 0,
    ) -> dict[str, Any]:
        """Save every output file of a job on the machine of this MCP server. It never replaces a file.

        With several tasks, each one gets the folder task-<id>.
        """
        job = await cluster.job(job_id, wait=wait_secs)
        wanted = [
            (task["task_id"], path if len(job["tasks"]) == 1 else f"{path}/task-{task['task_id']}", name)
            for task in job["tasks"]
            for name in task["outputs"]
        ]
        saved = [""] * len(wanted)
        failures: list[SynapseError] = []
        limiter = anyio.CapacityLimiter(DOWNLOADS)

        async with anyio.create_task_group() as group:

            async def save(index: int, task_id: int, place: str, name: str) -> None:
                try:
                    async with limiter:
                        content = await cluster.output(task_id, name)
                        written = await anyio.to_thread.run_sync(files.write_inside, place, name, content)
                        saved[index] = str(written)

                except SynapseError as error:
                    failures.append(error)
                    group.cancel_scope.cancel()

            for index, file in enumerate(wanted):
                group.start_soon(save, index, *file)

        if failures:
            raise failures[0]

        return {"job_id": job_id, "finished": job["finished"], "files": saved}
