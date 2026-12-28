<!-- mcp-name: io.github.synapseclouddev/synapse-mcp -->

<h1 align="center">synapse-mcp</h1>

<p align="center">
  <b>MCP server and Python library for distributed computing on your own machines.</b><br>
  Let Claude, ChatGPT, Codex, Gemini, Cursor or VS Code run commands, containers, WebAssembly and workflows on a
  <a href="https://github.com/synapseclouddev/synapse">Synapse</a> cluster.
</p>

---

Ask in plain language, such as "run the tests of this project on my Linux machine". The assistant lists the machines of your cluster, sends the project and the work, and reads its logs and results.

- **One cluster from the machines you have:** Linux, macOS and Windows, chosen by label, memory and CPU.
- **Parallel and distributed jobs:** shell commands, containers, WebAssembly batches and workflows with shards.
- **For assistants and for code:** 24 MCP tools and an asynchronous, typed Python client.

> [!TIP]
> In Claude on the web there is nothing to install: add the connector `https://mcp.synapsecloud.dev/mcp` and continue with your Synapse Cloud account. See [Claude on the web](https://github.com/synapseclouddev/synapse-mcp/blob/main/docs/setup.md#claude-on-the-web).

> [!WARNING]
> Commands run on your machines **without a sandbox**, with the permissions of the user that started each agent. Whoever controls the assistant controls those machines. Keep the approval of tool calls on, and read [Security](#security) first.

## Install and sign in

You need [uv](https://docs.astral.sh/uv/) and the admin token of a cluster. To create a cluster on your server, run [`synapse token`](https://github.com/synapseclouddev/synapse/blob/master/docs/getting-started.md), which asks for a password and prints the token:

```bash
synapse token --server http://127.0.0.1:7878 --email you@example.com
```

Sign in once, with the email and password of the cluster:

```bash
uvx synapsecloud-mcp login
```

It signs in to `https://server.synapsecloud.dev`. For a server of your own, add its address, and add `--token` to paste the admin token of the cluster in place of a password. It needs no account and the prompt does not show the token:

```bash
uvx synapsecloud-mcp login http://127.0.0.1:7878 --token
```

This also works with the server that the Synapse application runs on your computer: its **This machine** screen copies the admin token.

The token and the address of its server go to the keychain of your system, or without one to `~/.config/synapse-mcp/credentials.json`, which only you can read. A session lasts 7 days: then sign in again and restart the assistant. `uvx synapsecloud-mcp logout` ends the session and deletes the token.

Then the assistant runs:

```bash
uvx synapsecloud-mcp
```

The assistant starts this command for you.

> [!IMPORTANT]
> The package is `synapsecloud-mcp`. The package `synapse-mcp` on PyPI is an unrelated project of someone else: do not run it with your token.

## Connect Claude, ChatGPT and other MCP clients

Sign in first. For Claude Code, one command adds the server:

```bash
claude mcp add --scope user --transport stdio synapse -- uvx synapsecloud-mcp
```

Clients that take a JSON file use this:

```json
{
  "mcpServers": {
    "synapse": { "command": "uvx", "args": ["synapsecloud-mcp"] }
  }
}
```

ChatGPT connects only to remote servers, so its guide goes through the HTTP transport and a tunnel.

| Assistant | Guide | File |
|---|---|---|
| Claude on the web, Desktop and mobile | [Guide](https://github.com/synapseclouddev/synapse-mcp/blob/main/docs/setup.md#claude-on-the-web) | none |
| Claude Code | [Guide](https://github.com/synapseclouddev/synapse-mcp/blob/main/docs/setup.md#claude-code) | [`claude-code.json`](https://github.com/synapseclouddev/synapse-mcp/blob/main/examples/claude-code.json) |
| Claude Desktop | [Guide](https://github.com/synapseclouddev/synapse-mcp/blob/main/docs/setup.md#claude-desktop) | [`claude-desktop.json`](https://github.com/synapseclouddev/synapse-mcp/blob/main/examples/claude-desktop.json) |
| OpenAI Codex CLI | [Guide](https://github.com/synapseclouddev/synapse-mcp/blob/main/docs/setup.md#openai-codex-cli) | [`codex.toml`](https://github.com/synapseclouddev/synapse-mcp/blob/main/examples/codex.toml) |
| ChatGPT | [Guide](https://github.com/synapseclouddev/synapse-mcp/blob/main/docs/setup.md#chatgpt) | [`chatgpt-tunnel.sh`](https://github.com/synapseclouddev/synapse-mcp/blob/main/examples/chatgpt-tunnel.sh) |
| Gemini CLI | [Guide](https://github.com/synapseclouddev/synapse-mcp/blob/main/docs/setup.md#gemini-cli) | [`gemini-cli.json`](https://github.com/synapseclouddev/synapse-mcp/blob/main/examples/gemini-cli.json) |
| Cursor | [Guide](https://github.com/synapseclouddev/synapse-mcp/blob/main/docs/setup.md#cursor) | [`cursor.json`](https://github.com/synapseclouddev/synapse-mcp/blob/main/examples/cursor.json) |
| VS Code | [Guide](https://github.com/synapseclouddev/synapse-mcp/blob/main/docs/setup.md#vs-code) | [`vscode.json`](https://github.com/synapseclouddev/synapse-mcp/blob/main/examples/vscode.json) |

## Guides

The [tutorials of Synapse](https://github.com/synapseclouddev/synapse/blob/master/docs/tutorials.md) go from a first cluster to [connecting an assistant](https://github.com/synapseclouddev/synapse/blob/master/docs/tutorial-connect-assistant.md). When something fails, start with [the problems of the connection](https://github.com/synapseclouddev/synapse-mcp/blob/main/docs/setup.md#problems) and the [troubleshooting by symptom](https://github.com/synapseclouddev/synapse/blob/master/docs/troubleshooting.md).

## Tools

Each name is an object and an action. The tools that send work take the same arguments in the same order.

| Tool | What it does | Marked as |
|---|---|---|
| `jobs_run` | Runs a shell command, or one in a container, on one machine | Destructive |
| `jobs_test` | Splits a test suite over the machines | Destructive |
| `jobs_wasm` | Runs a WebAssembly module on input files, in batches | Destructive |
| `jobs_list`, `jobs_get` | Jobs and their tasks | Read only |
| `jobs_results` | Counts and failures of a test suite, joined from all its parts | Read only |
| `jobs_cancel`, `workflows_cancel` | Stops the work and kills its commands | Destructive |
| `jobs_free`, `workflows_free` | Deletes the files of finished work and keeps its logs | Destructive |
| `tasks_get` | Events of a task, and what each machine lacks to run it | Read only |
| `tasks_log` | Log of a command, also while it runs | Read only |
| `tasks_output` | A result as text or base64, up to 1 MiB. A missing name lists the ones the task has | Read only |
| `tasks_save`, `jobs_save` | Saves one result, or all those of a job, in `SYNAPSE_MCP_FILES`, never over a file | Write |
| `workflows_run` | Runs stages that depend on each other, with shards | Destructive |
| `workflows_import` | Previews a GitHub Actions, Jenkins or Synapse pipeline and, once approved, runs it | Destructive |
| `workflows_list`, `workflows_get` | Workflows and their stages | Read only |
| `nodes_list` | Machines, their labels, tools, state and use | Read only |
| `nodes_add` | Commands that add a machine | Read only |
| `nodes_drain`, `nodes_resume` | Stops and restarts new work on a machine | Write |
| `nodes_install` | Installs a missing tool, such as Go, on a machine that allows it | Destructive |
| `nodes_revoke` | Removes a machine for good | Destructive |
| `cluster_get` | Address, owner, use and limits of the cluster and of the key | Read only |

The hosted server has all of them except `tasks_save` and `jobs_save`, because it has no directory of yours.

The marks are hints: the assistant decides whether to ask you before a call.

## Limits for an assistant

A key of an application limits what one assistant can do: the time, CPU and memory of a task, the tasks at once and the CPU time of a day. It reads only its own work, and it cannot manage machines. Create one with the [Synapse CLI](https://github.com/synapseclouddev/synapse/blob/master/docs/cli-reference.md#synapse-key), from server release 0.16, and use it as `SYNAPSE_TOKEN`:

```bash
synapse key create --max-secs 1800 --max-cpu 4 --daily-cpu-secs 36000 my-assistant
```

`cluster_get` shows the limits of the key and its use today. The owner sees what each application ran with `jobs_list` and its `application`.

The hosted server also takes a key where it asks for a token.

Commands run with or without a container, as before 0.8. To allow only containers, create the key with `--containers-only`, or start the agent of a machine with `synapse agent --containers-only`. Both are off by default. A command without an `image` is then refused, and the machine needs Docker.

## Project folders

A command can start in a copy of your project, on any machine of the cluster, and bring files back. It needs Synapse 0.13 on the server and on the machine.

The local server, which the assistant starts on your computer, sends any folder that you can read: give an absolute path, a path with `~`, or a path relative to the directory where the server runs. **Whoever can use the server can send any of those folders to the cluster.** Keep the approval of tool calls on. Directories of credentials, such as `~/.ssh` and `~/.aws`, are never sent.

To limit it to some folders, name them in the environment of the server:

```bash
claude mcp add --scope user --transport stdio --env SYNAPSE_MCP_PROJECTS=/path/to/project synapse -- uvx synapsecloud-mcp
```

Then ask, for example, "run the tests of this project on the cluster". `jobs_run` and `workflows_run` take:

| Argument | Meaning |
|---|---|
| `folder` | Folder to send. With `SYNAPSE_MCP_PROJECTS`, inside those folders, and `.` is the first one |
| `project` | A folder sent before, by the id of an earlier answer or of `push` |
| `artifacts` | Files to bring back, such as `dist/*.whl` or `reports/**/*.xml`, also when the command fails |
| `return_patch` | Brings back what the command changed as `changes.patch`, for `git apply` |

- **Only changes travel.** The server keeps each file once, and the machine keeps what it had.
- **Git chooses the files:** the tracked ones and the new ones that `.gitignore` does not name. It needs `git` on this computer, and the folder does not need to be a repository.
- **Secrets stay here**, even when Git tracks them: files with names such as `.env`, `*.key` or `id_ed25519`, and files with a private key or a known kind of token. A `.pem` file travels only when all its blocks are certificates, revocation lists or public keys. Links and files above the upload limit stay too. The answer names the files left out in `sent.left_out` and counts them in `sent.left_out_total`: a run that needs one can fail or give another result. This is a safety net and does not know every secret: keep them out of the project.

The hosted server and the [HTTP transport](#http-transport) do not have this: the hosted server cannot read your computer, and the HTTP transport reads only the folders in `SYNAPSE_MCP_PROJECTS` and `SYNAPSE_MCP_FILES`. Install the local server, or send the folder from a terminal and give the assistant the id it prints:

```bash
uvx synapsecloud-mcp push /path/to/project
```

## Code from Git

When the code is already pushed, `jobs_run`, `jobs_test` and `workflows_run` take `repository` and `ref` in place of `folder` and `project`, also on the hosted server:

```json
{"repository": "owner/name", "ref": "v1.2.0", "command": "make test", "cache": "name"}
```

- **The machine fetches the code**, with its own Git and its own access, into the empty directory of the task, which is deleted at the end. The server of this package never contacts the repository. The machine, or the `image`, needs `git`. With an `image`, the fetch runs inside the container, with the access of the image only: for a private repository, run without one or use an image that has access.
- **`repository`** is `owner/name` on GitHub, or an `https` or `ssh` address. An address with a password or a token is refused: give the machine its access instead, such as an SSH key or a credential helper.
- **`ref`** is a branch, a tag or a full commit hash, and the default branch without it. Each part of a test run and each stage fetches on its own, so give a commit hash when all must see the same code.
- **Only one commit travels:** no history, submodules or Git LFS files.
- **`return_patch`** needs a `folder` or a `project`. Return what the command writes with `artifacts`.

The fetch is a few lines of `sh` before your command, which you can read in the task. It needs a machine that runs `sh`: `shell: cmd` is refused.

## Long runs

- **A run returns its id at once.** Follow it with `jobs_get` and `wait_secs`, or give `wait_secs` to the run itself when it is short. While a tool waits, it reports how many tasks ended.
- **`request_key` makes a run safe to repeat.** After a lost connection, the same call with the same key finds the first run, for as long as the server keeps it. Another call with that key is refused.
- **Failures come with their errors.** `jobs_get` adds the lines around the errors of the first tasks that failed, and `tasks_log` takes `errors_only`.
- **A log is read once.** Pass the `end` of an answer as `start` to get only what is new.

They need Synapse 0.14 on the server. An older one ignores `request_key` and returns the last lines of the log.

## Import a pipeline

`workflows_import` takes a Synapse YAML file, a GitHub Actions workflow or a Jenkinsfile, as `text` or as a `path` inside `SYNAPSE_MCP_FILES`, with the `repository`, `ref` and `inputs` it needs. The server translates it.

- **The first call runs nothing.** It returns the format, the stages with what each needs, the gaps, the changes, the code of other people that the machines download and run, the parameters and whether the code is needed.
- **The call with `approved`** translates again and runs those stages, with `wait_secs`, `wait_for_node` and `request_key` as in `workflows_run`. Give a commit as `ref` so that both calls read the same code.

It needs a Synapse server that imports pipelines.

## Tests on many machines

"Run the tests of this project in parallel" makes the assistant call `jobs_test` with your folder. It makes one part for each machine that can take one, or as many as `parts` says, and `jobs_results` joins their reports: the counts, and each failure with its message and the task that has its log.

| `runner` | How the suite is split | Command, unless you give one |
|---|---|---|
| `pytest` | By file: each part gets every n-th `test_*.py` or `*_test.py` | `python -m pytest` |
| `nextest` | By test, with `--partition` of [cargo-nextest](https://nexte.st) | `cargo nextest run` |
| `jest`, `vitest` | By file, with their own `--shard` | `npx jest`, `npx vitest run` |
| `custom` | By your command, from `SYNAPSE_SHARD`, which starts at 1, and `SYNAPSE_SHARDS`. It may write a JUnit report to `synapse-report.xml` | none |

- **`setup`** runs before the tests in each part, such as `pip install -e .[test]`. The runner must be on the machine, or in the `image`.
- **`cache`** names a folder that stays on each machine, so the next run does not download the dependencies again. `jobs_run` and the stages of `workflows_run` take it too. The path is in `SYNAPSE_CACHE`.
- **A stage reads the files of an earlier one** with `files_from`: they are in `needs/<stage>/<shard>/`.

They need Synapse 0.14 on the server and on the machines.

## Machines

```bash
uvx synapsecloud-mcp join-token
```

`join-token` shows the secret that `synapse agent --token` takes to add a machine. It refuses to write to a file or a pipe.

`nodes_add` leaves that secret out. To let the assistant read it, set `SYNAPSE_MCP_SHOW_JOIN_TOKEN=1` in the environment of the server. The risk:

- The token then reaches the provider of the assistant and the history of the conversation, and instructions hidden in a log or a result may try to copy it elsewhere.
- Whoever has it can add a machine of their own, which then receives your commands, variables and input files, and can return false results.
- It comes from the admin token and cannot be changed alone. Revoking a machine does not stop the token from adding another.

Keeping it out of the tools does not hide it from your machines: `synapse agent` holds it, and commands run without a sandbox.

`nodes_revoke` cannot be undone. For maintenance use `nodes_drain`.

## Library

The package is `synapsecloud-mcp` and the import is `synapse_mcp`.

```bash
pip install synapsecloud-mcp
```

```python
import asyncio

from synapse_mcp import Cluster, Placement


async def main() -> None:
    async with Cluster() as cluster:
        for node in await cluster.nodes():
            print(node["name"], node["state"])

        job = await cluster.run("uname -a", placement=Placement(runs_on=["linux"]), wait=30)

        if job["finished"]:
            print(job["log"]["text"])


asyncio.run(main())
```

`Cluster()` takes `SYNAPSE_TOKEN` or your stored login, and `Cluster(url, token)` takes them from you. `await Cluster.login(email, password, url)` opens a session.

WebAssembly modules and workflows:

```python
job = await cluster.submit(module_bytes, {"a.png": data}, args=["/in", "/out", "256"], wait=60)
name = job["tasks"][0]["outputs"][0]
result = await cluster.output(job["tasks"][0]["task_id"], name)

workflow = await cluster.run_workflow(
    [{"name": "build", "command": "make"}, {"name": "report", "command": "echo ok", "needs": ["build"]}],
    wait=60,
)
```

| Method | What it does |
|---|---|
| `nodes`, `details` | Machines, use and limits of the cluster |
| `info` | The same as the server sends it, with the join token |
| `install` | Installs a tool of the catalog on a machine |
| `drain`, `resume`, `revoke` | State of a machine, by the `key` of `nodes` |
| `add_machine` | Commands that add a machine. `show_join_token=True` includes the secret |
| `run` | A command, or a command in a container. `repository` and `ref` start it in code from Git, as in `run_tests` and `run_workflow` |
| `submit`, `upload_module` | A WebAssembly module on input files |
| `send_project` | Sends a folder and returns the `project` for `run` and `run_workflow` |
| `job`, `jobs`, `task`, `log`, `output` | State, logs and results |
| `cancel` | Stops a job |
| `free`, `free_workflow` | Deletes the files of finished work |
| `run_workflow`, `workflow`, `workflows`, `cancel_workflow` | Workflows |
| `login`, `logout` | Session of the owner of a cluster |

Every method is asynchronous and raises `SynapseError`: `ServerError` carries the `status` of a refusal, and `ConfigError` means the address or the token cannot be used.

The [Python SDK of Synapse](https://github.com/synapseclouddev/synapse/tree/master/sdk/python) is synchronous, has futures with retries for tasks, and has no login, workflows or logs. This library keeps its names `Cluster`, `nodes`, `info`, `run`, `submit`, `ServerError` and `SynapseError`.

## Skills

[`skills/`](https://github.com/synapseclouddev/synapse-mcp/blob/main/skills) teaches an assistant these tasks. See [how to install them](https://github.com/synapseclouddev/synapse-mcp/blob/main/docs/setup.md#skills).

| Skill | Task |
|---|---|
| [`synapse-connect`](https://github.com/synapseclouddev/synapse-mcp/blob/main/skills/synapse-connect/SKILL.md) | Check the connection and do a first run |
| [`synapse-manage-machines`](https://github.com/synapseclouddev/synapse-mcp/blob/main/skills/synapse-manage-machines/SKILL.md) | List, add, drain and remove machines |
| [`synapse-run-job`](https://github.com/synapseclouddev/synapse-mcp/blob/main/skills/synapse-run-job/SKILL.md) | Run a command or a container |
| [`synapse-run-tests`](https://github.com/synapseclouddev/synapse-mcp/blob/main/skills/synapse-run-tests/SKILL.md) | Split a test suite over the machines |
| [`synapse-run-wasm`](https://github.com/synapseclouddev/synapse-mcp/blob/main/skills/synapse-run-wasm/SKILL.md) | Run a WebAssembly module on input files |
| [`synapse-run-workflow`](https://github.com/synapseclouddev/synapse-mcp/blob/main/skills/synapse-run-workflow/SKILL.md) | Run stages that depend on each other |
| [`synapse-import-pipeline`](https://github.com/synapseclouddev/synapse-mcp/blob/main/skills/synapse-import-pipeline/SKILL.md) | Preview and run an existing pipeline file |
| [`synapse-diagnose-job`](https://github.com/synapseclouddev/synapse-mcp/blob/main/skills/synapse-diagnose-job/SKILL.md) | Find why a job failed |
| [`synapse-troubleshoot`](https://github.com/synapseclouddev/synapse-mcp/blob/main/skills/synapse-troubleshoot/SKILL.md) | Find the fix from a symptom |

The plugin for Claude Code, in [`plugin/`](https://github.com/synapseclouddev/synapse-mcp/blob/main/plugin), has these skills and the hosted server:

```
/plugin install synapsecloud --marketplace synapseclouddev/synapse-mcp
```

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `SYNAPSE_URL` | `https://server.synapsecloud.dev` | Address of the Synapse server for `SYNAPSE_TOKEN`. With a login, it must be empty or the address of the login |
| `SYNAPSE_TOKEN` | the login | [Key of an application](#limits-for-an-assistant), admin token, or a session token of the owner. Replaces the login |
| `SYNAPSE_MCP_SHOW_JOIN_TOKEN` | off | `1` lets `nodes_add` return the join token. Read [the risk](#machines) first |
| `SYNAPSE_MCP_FILES` | none | The one directory that tools may read inputs from and save results to. Without it, file paths are refused. Use a directory made only for this, never your home or a project |
| `SYNAPSE_MCP_PROJECTS` | none | Limits the [project folders](#project-folders) that tools may send to these, separated by `:`, or by `;` on Windows. `SYNAPSE_MCP_FILES` may be sent too. Without it, the local server sends any folder you can read, and the HTTP transport only `SYNAPSE_MCP_FILES`. Tools never write to them |
| `SENTRY_DSN` | none | Reports errors to that Sentry project, without messages, arguments, results or anything that identifies you. [What is sent](https://github.com/synapseclouddev/synapse-mcp/blob/main/PRIVACY.md#error-reports) |

For the HTTP transport:

| Variable | Default | Meaning |
|---|---|---|
| `SYNAPSE_MCP_TOKEN` | required | Bearer token that clients must send. 32 characters or more, and not the token of the cluster |
| `SYNAPSE_MCP_HOST` | `127.0.0.1` | Address to bind. Also `--host` |
| `SYNAPSE_MCP_PORT` | `8765` | Port. Also `--port` |
| `SYNAPSE_MCP_ALLOWED_HOSTS` | none | Public names of the server, separated by commas. Required to bind anything but loopback |

## HTTP transport

```bash
export SYNAPSE_MCP_TOKEN=$(openssl rand -hex 32)

uvx synapsecloud-mcp --transport http
```

The endpoint is `http://127.0.0.1:8765/mcp`. Requests are limited to 4 MiB: put larger modules and inputs in `SYNAPSE_MCP_FILES`.

Every request needs `Authorization: Bearer $SYNAPSE_MCP_TOKEN`, and the server does not start without that variable. The stdio transport needs none.

It has no TLS. To reach it from another machine, put a reverse proxy with TLS in front, leave the bind on `127.0.0.1` and set `SYNAPSE_MCP_ALLOWED_HOSTS` to the public name.

## Hosted server with OAuth

`https://mcp.synapsecloud.dev/mcp` runs this transport for Synapse Cloud. Each person agrees once in the [dashboard](https://app.synapsecloud.dev), where they are usually signed in already, and reaches only their own cluster.

You can run it for a Synapse server of your own, 0.12.0 or newer:

```bash
export SYNAPSE_URL=https://synapse.example.com
export SYNAPSE_MCP_PUBLIC_URL=https://mcp.example.com

uvx synapsecloud-mcp --transport oauth
```

| Variable | Default | Meaning |
|---|---|---|
| `SYNAPSE_MCP_PUBLIC_URL` | required | Public `https` address, without a path. The endpoint is this address and `/mcp` |
| `SYNAPSE_URL` | `https://server.synapsecloud.dev` | The Synapse server where people have their clusters. `http` only on the same machine or a private network |
| `SYNAPSE_MCP_DASHBOARD` | see below | Address of the dashboard where people sign in |
| `SYNAPSE_MCP_CLIENTS` | Claude and Claude Code | Client ID Metadata Documents of the applications that may ask for access, separated by commas |
| `SYNAPSE_MCP_STATE` | nothing, `/data` in the image | Folder that keeps the grants over a restart. In a container, mount a volume there |
| `SYNAPSE_MCP_HOST`, `SYNAPSE_MCP_PORT` | `127.0.0.1`, `8765` | Address to bind |

How people sign in depends on the dashboard:

| Your server | Set | What people see |
|---|---|---|
| Synapse Cloud | nothing | `https://app.synapsecloud.dev` and one button |
| Yours, with a [dashboard](https://github.com/synapseclouddev/synapse-cloud) | `SYNAPSE_MCP_DASHBOARD` here, and `SYNAPSE_MCP` with the public address of this server in the dashboard | Your dashboard and one button |
| Yours, without a dashboard | nothing | A page of this server that asks for the admin token of the cluster |

The page without a dashboard uses the token once, to open a session, and does not store it. The cluster needs an owner: `synapse token --email` gives it one.

- It is an OAuth 2.1 server: authorization code with PKCE `S256`, exact redirect addresses, resource indicators and no client registration.
- An access token lasts 15 minutes. Refresh tokens change on each use, and using an old one ends the access, except in the 30 seconds after its change: a repeated request then gets the same new refresh token. After 7 days the person connects again.
- A request to connect can only be finished in the browser that started it, within 15 minutes, and after a click. Attempts are limited by address.
- Grants live in the memory of one process, and two copies cannot share the load. `SYNAPSE_MCP_STATE` keeps them on disk too: digests of the tokens, and the session encrypted with the refresh token, which the server does not store. After a restart the application renews its access alone. **Without that folder, or without a volume for it, a restart asks everyone to connect again.**
- It does not start with `SYNAPSE_TOKEN`, `SYNAPSE_MCP_TOKEN`, `SYNAPSE_MCP_FILES`, `SYNAPSE_MCP_PROJECTS` or `SYNAPSE_MCP_SHOW_JOIN_TOKEN` set, so no token of the operator can serve other people.
- It needs a proxy with TLS in front, which must add the address of the person to the end of `X-Forwarded-For`. The [`Dockerfile`](https://github.com/synapseclouddev/synapse-mcp/blob/main/Dockerfile) runs it.

## Security

- **Both tokens give shell access to your machines.** Treat `SYNAPSE_MCP_TOKEN` as you treat the admin token.
- **Passwords never pass through a tool**, and the server with OAuth never asks for one. Tokens are never logged or returned by one, except the join token when you set `SYNAPSE_MCP_SHOW_JOIN_TOKEN=1`.
- **Tokens come from your login or the environment**, not from arguments, and redirects are not followed.
- **A stored token only goes to the server it was stored with.** `SYNAPSE_TOKEN` goes to `SYNAPSE_URL`, or to the hosted server without it: set both for a server of your own.
- **At an `http://` address the token can be read on the network.** Use `https://`, a VPN or the same machine.
- **Logs and results can carry instructions meant for the assistant.** The server tells it to treat them as data, which reduces the risk and does not remove it. Keep approvals on.
- **What you send is visible to the operator of the Synapse server**, and what the tools return is visible to the provider of the assistant.
- `jobs_wasm` tasks run in a sandbox without network. The other runs do not.

## Privacy

See [PRIVACY.md](https://github.com/synapseclouddev/synapse-mcp/blob/main/PRIVACY.md).

## Development

```bash
poetry install --with dev,code-quality
poetry run ruff check --config=.code_quality/ruff.toml synapse_mcp/ tests/
poetry run ruff format --config=.code_quality/ruff.toml --check synapse_mcp/ tests/
poetry run mypy --config-file=.code_quality/mypy.ini synapse_mcp/ tests/
poetry run pytest
```

The tests use a fake server. To also run a real one with an agent on this machine, name a built `synapse` and, for WebAssembly, the `image-resize` example of its repository:

```bash
SYNAPSE_TEST_BINARY=/path/to/synapse SYNAPSE_TEST_MODULE=/path/to/image-resize.wasm poetry run pytest
```

See [CONTRIBUTING.md](https://github.com/synapseclouddev/synapse-mcp/blob/main/CONTRIBUTING.md) for commits and branches, and [CHANGELOG.md](https://github.com/synapseclouddev/synapse-mcp/blob/main/CHANGELOG.md) for what changed.

## License

[Apache License 2.0](https://github.com/synapseclouddev/synapse-mcp/blob/main/LICENSE)
