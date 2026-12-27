---
name: synapse-run-workflow
description: Runs several commands or container steps that depend on each other on a Synapse cluster, such as build, sharded tests and a report, or a Synapse YAML, GitHub Actions or Jenkins pipeline file. Use when the user asks for a pipeline, parallel shards or a run that can be cancelled.
---

# Run a workflow on Synapse

1. Call `nodes_list` to see the systems and labels that exist.
2. Write the stages. Those without `needs` start at the same time.
3. Commands have no sandbox. When the cluster says that they run only in a container, give each stage an `image` that has its tools. Show the user every command and the machines it may reach, and wait for a yes.
4. Call `workflows_run` once and keep its `id`.
5. Follow it with `workflows_get` and `wait_secs: 30` until `finished` is true.
6. For the log of a stage, take its `job_id`, read the tasks with `jobs_get`, then call `tasks_log`.
7. Report each stage with its `state` and `reason`. Use `workflows_cancel` when the user asks to stop.

## Rules

- When the server says that the access ended, the user connects Synapse again in the assistant. Never ask in the chat for what the user signs in with.
- Each stage starts in a new copy of the project `folder`, or in an empty directory, maybe on another machine. To use files of an earlier stage, name them in its `artifacts` and name that stage in `files_from`: they arrive in `needs/<stage>/<shard>/`, where the shard is 1 when the stage has no `shards`.
- `cache` names a folder that stays on each machine between runs, for dependencies. Commands find it in the variable `SYNAPSE_CACHE`.
- `shards: 4` runs four copies. Each one finds its number, from 1, in the variable `SYNAPSE_SHARD`, and how many there are in `SYNAPSE_SHARDS`.
- `when: always` runs a stage after a failure too, and `optional: true` keeps a failure from failing the workflow.

## From a pipeline file

For a Synapse YAML file, a GitHub Actions workflow or a Jenkinsfile, do not write the stages yourself.

1. Call `workflows_import` without `approved`, with the file as `pipeline.text` or `pipeline.path`, and `repository`, `ref` and `inputs` when it needs them.
2. Show the user the stages, every gap and change, every source, the parameters and whether it needs the code. Wait for a yes.
3. Call it again with the same arguments, `approved: true` and a `request_key`, then follow the workflow as above.

When the server is too old to import, tell the user to update it.

## Example

Two stages. The first runs the tests in four copies, and the second starts when all of them end well. Write the real command of the user in each `command`.

```json
{
  "stages": [
    { "name": "test", "image": "node:22", "shards": 4, "command": "tests of one shard" },
    { "name": "report", "needs": ["test"], "command": "the report" }
  ]
}
```
