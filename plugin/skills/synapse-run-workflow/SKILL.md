---
name: synapse-run-workflow
description: Runs several shell or container steps that depend on each other on a Synapse cluster, such as build, sharded tests and a report, or a Synapse workflow YAML file. Use when the user asks for a pipeline, parallel shards or a run that can be cancelled.
---

# Run a workflow on Synapse

1. Call `list_nodes` to see the systems and labels that exist.
2. Write the stages. Those without `needs` start at the same time.
3. Commands have no sandbox. Show the user every command and the machines it may reach, and wait for a yes.
4. Call `run_workflow` once and keep its `id`.
5. Follow it with `get_workflow` and `wait_secs: 30` until `finished` is true.
6. For the log of a stage, take its `job_id`, read the tasks with `get_job`, then call `get_task_log`.
7. Report each stage with its `state` and `reason`. Use `cancel_workflow` when the user asks to stop.

## Rules

- When the server says the token is wrong or the session ended, the user connects Synapse again in the settings of the assistant or, when the server runs on this computer, runs `synapse-mcp login` in a terminal. Never ask for a password or a token in the chat.
- Each stage starts in a new copy of the project `folder`, or in an empty directory, maybe on another machine. To use files of an earlier stage, name them in its `artifacts` and name that stage in `files_from`: they arrive in `needs/<stage>/`, and in `needs/<stage>/<shard>/` when it has shards.
- `cache` names a folder that stays on each machine between runs, for dependencies. Commands find it in `SYNAPSE_CACHE`.
- `shards: 4` runs four copies. Each reads `SYNAPSE_SHARD`, from 1, and `SYNAPSE_SHARDS`.
- `when: always` runs a stage after a failure too, and `optional: true` keeps a failure from failing the workflow.

## From a Synapse YAML file

| YAML | Stage |
|---|---|
| Key of the job | `name` |
| `steps[].run` | `command`, with all lines joined by `&&` |
| `runs-on` | `runs_on`, as a list |
| `needs`, `avoid`, `tolerates` | The same names, as lists |
| `memory: 2g` | `memory_mb: 2048` |
| `cpu` | `cpus` |
| `timeout-secs` | `timeout_secs` |
| `image`, `shell`, `shards`, `retries` | The same names |

## Example

```json
{
  "stages": [
    {
      "name": "test",
      "image": "node:22",
      "shards": 4,
      "command": "git clone --depth 1 https://github.com/you/web . && npm ci && npx jest --shard=$SYNAPSE_SHARD/$SYNAPSE_SHARDS"
    },
    { "name": "report", "needs": ["test"], "command": "echo all good" }
  ]
}
```
