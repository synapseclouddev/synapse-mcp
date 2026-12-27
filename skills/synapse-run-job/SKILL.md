---
name: synapse-run-job
description: Runs one shell command, container or WebAssembly module on the machines of a Synapse cluster and brings back its log and files. Use when the user asks to run something on their machines, nodes or cluster. Not for several steps that depend on each other.
---

# Run a job on Synapse

1. Call `list_nodes`. Use machines in state `online` or `busy` that are not `drained`. Commands need `shell: true`, and an `image` needs the label `docker`.
2. Pick the tool:
   - `run_command` for a shell command, or a command in a container with `image`.
   - `run_tests` for the test suite of a project, in place of `run_command`. It splits the suite over the machines, and `get_test_results` gives the counts and the failures.
   - `run_wasm` for a `wasm32-wasip1` module that reads `/in` and writes `/out`.
3. Commands have no sandbox. Show the user the exact command and the machines it may reach, and wait for a yes. Say so when the command deletes, installs, publishes or changes settings.
4. Choose the machine with `placement`: `runs_on: ["linux"]`, or `["node:office-mac"]` for one by name. Reserve `memory_mb` for heavy work.
5. To build or test a project, give its `folder`, or the `project` that `synapsecloud-mcp push` prints when the server is not on this computer. Ask for reports and binaries with `artifacts`, and for changed code with `return_patch`. Give runs of one project the same `cache`, so the machine keeps its dependencies. Read `sent.left_out`: it names the files that did not travel.
6. Send it once. Give it a `request_key`, such as `tests-<commit>`, and `wait_secs` when it is short. If `finished` is false, call `get_job` with `wait_secs: 30` until it ends. Never send it again to check it. `cancel_job` stops it.
7. Report the result: `done` and `failed`, the machine, and the lines of the log that matter. If it failed, use the skill `synapse-diagnose-job`.

## Rules

- When the server says the token is wrong or the session ended, the user connects Synapse again in the settings of the assistant or, when the server runs on this computer, runs `synapse-mcp login` in a terminal. Never ask for a password or a token in the chat.
- A command starts in a copy of the project, or in an empty directory, that is deleted at the end. Only its log, its `artifacts` and the patch come back, also when it fails. Save them all with `save_job_outputs`, when that tool exists, and apply `changes.patch` with `git apply` after you read it.
- Ask for `retries` only when the command can safely run twice.
- Do not put secrets in `command` or `env`: the operator of the server can read them.
- When a call that sends work ends with `cannot reach`, the work may have started. Repeat the same call with the same `request_key`: it finds the first run. Without a key, check `list_jobs` first.

## WebAssembly inputs and outputs

- Give each input a `name` and one of `text`, `base64` or `path`. A `path` is inside the directory of `SYNAPSE_MCP_FILES` and works only when the server runs on this computer.
- Set `batch_size` to spread many inputs over machines.
- Keep the `module_sha` of the answer and pass it as `module: {"sha": ...}` to use the module again.
- Each task lists its `outputs`. Read a small one with `get_task_output` and keep a large one with `save_task_output`, when that tool exists.
