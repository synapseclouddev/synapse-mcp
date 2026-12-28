# Submit to the Claude directory

Two listings, submitted by hand at [claude.ai/directory/manage](https://claude.ai/directory/manage), both from the same organization so that they can be paired: first the connector, then the plugin. Submitting needs a paid Claude plan and, on Team and Enterprise, an owner. The terms are the [Software Directory Terms](https://support.claude.com/en/articles/13145338-anthropic-software-directory-terms) and the [Software Directory Policy](https://support.claude.com/en/articles/13145358-anthropic-software-directory-policy).

## Before you submit

- [ ] `https://mcp.synapsecloud.dev/mcp` answers `401` without a token.
- [ ] The server is a [custom connector](setup.md#claude-on-the-web) in your Claude account and **you ran each of the 24 tools** in a conversation. The form asks you to confirm it.
- [ ] The [privacy policy of the website](https://app.synapsecloud.dev/privacy) opens and names `mcp.synapsecloud.dev`.
- [ ] The reviewer cluster below exists.
- [ ] You read [Risks of the review](#risks-of-the-review).

## Connector

| Field | Value |
|---|---|
| Type | MCP connector |
| URL | `https://mcp.synapsecloud.dev/mcp` |
| Users connect to different URLs | No |
| Server name | `Synapse Cloud` |
| One-liner | `Run commands, containers, WebAssembly and workflows on your own machines, and read their logs and results.` |
| Categories | The closest to developer tools and infrastructure in the list of the form |
| Documentation URL | `https://github.com/synapseclouddev/synapse-mcp/blob/main/docs/setup.md#claude-on-the-web` |
| Privacy policy URL | `https://app.synapsecloud.dev/privacy` |
| Support contact | `support@actionplatform.io` |
| Icon | [`plugin/icon.png`](../plugin/icon.png), 1024 by 1024 |
| Slug | `synapse-cloud`. It cannot change after it is published |
| Allowed link URIs | None |
| Screenshots | None: it has no interactive views |

Description:

```text
Synapse Cloud joins the computers you already have into one cluster: Linux, macOS and Windows machines, chosen by label, memory and CPU. This connector lets Claude work with that cluster.

- See which machines are online, their systems, labels and current use.
- Run a shell command or a container on one machine and read its log.
- Run WebAssembly modules over many input files in a sandbox without network.
- Run workflows with stages, dependencies and parallel shards, and cancel them.
- Import a GitHub Actions or Jenkins pipeline, preview it and run it.
- Find out why a job failed, waits or was refused.
- Drain, resume or remove a machine.

You connect with your Synapse Cloud account, and Claude reaches only your cluster. Access ends after 7 days.

Commands and containers run on your machines, with the permissions of the user that started the Synapse agent on each. Keep the approval of these tools on and read each command before you allow it.
```

### Use cases

| Field | Value |
|---|---|
| Primary use cases | `Run builds, tests, scripts and batch work on machines you own, follow them, and diagnose the ones that fail, without opening a terminal on each machine.` |
| Needed before connecting | `A free Synapse Cloud cluster, created at app.synapsecloud.dev with an email and a password, and at least one computer that runs the Synapse agent.` |
| Reads or writes | Both |

Example prompts:

1. `Which of my Synapse machines are online, and how busy are they?`
2. `Run "df -h" on my Linux machine and tell me which disk is almost full.`
3. `Run a workflow with a stage that prints its shard number in three shards, and a report stage after it.`
4. `Why did my last job fail?`
5. `Drain the machine office-mac, I need to restart it.`

### Company, authentication and data

| Field | Value |
|---|---|
| Company name | **You fill this in:** the legal name that owns `synapsecloud.dev` |
| Company website | `https://app.synapsecloud.dev` |
| Primary contact | **You fill this in:** a person who reads email, for the updates of the review |
| Authentication requirement | Always required |
| Authentication method | OAuth 2.0 with the client of Claude (Client ID Metadata Document). There is no client ID or secret to enter |
| Underlying API | Our own |
| Personal health data | No |
| Sponsored content | No |

### Tools

All have a title and hints, which the form reads from the server.

| Kind | Tools |
|---|---|
| Read only | `nodes_list`, `cluster_get`, `nodes_add`, `jobs_list`, `jobs_get`, `jobs_results`, `tasks_get`, `tasks_log`, `tasks_output`, `workflows_list`, `workflows_get` |
| Write | `nodes_drain`, `nodes_resume` |
| Destructive | `jobs_run`, `jobs_test`, `jobs_wasm`, `workflows_run`, `workflows_import`, `jobs_cancel`, `workflows_cancel`, `nodes_revoke`, `nodes_install` |

### Compliance

The seven statements are yours to accept. What the server does about each:

| Statement | Fact |
|---|---|
| Directory guidelines | See [Risks of the review](#risks-of-the-review) |
| First-party API | It calls only `server.synapsecloud.dev`, which is ours |
| Financial transactions | None |
| Media generation | None |
| Prompt injection | Tool descriptions hold no hidden instructions. The server tells the assistant to treat logs, results and names as data |
| Conversation data | It receives only the arguments of the tools and stores none of them. The Synapse server keeps the jobs for 24 hours |
| Public documentation | The documentation URL above |

## Plugin

| Field | Value |
|---|---|
| Type | Plugin bundle |
| Repository | `synapseclouddev/synapse-mcp`. Connect a GitHub account that can push to it |
| Plugin path | `plugin` |
| Branch | `main` |
| Name, description, icon, author, license | Read from [`plugin.json`](../plugin/.claude-plugin/plugin.json) and its [README](../plugin/README.md) |
| Contact email | `support@actionplatform.io` |
| Handles personal data | Yes: the email of the account, and whatever the user puts in commands and files |
| Sends data elsewhere | Yes: to `mcp.synapsecloud.dev`, and from there to `server.synapsecloud.dev` |
| Retention | Finished jobs and workflows, 24 hours. Sessions, 7 days at most. The account, until its removal is asked for |
| For people under 18 | **You decide.** The terms of Synapse say nothing about age |

The name `synapsecloud` cannot change after it is published. Check the folder before you submit:

```bash
claude plugin validate plugin
```

The directory follows `main`: each merge that changes `plugin/` becomes a new version and is scanned again.

## Reviewer cluster

A reviewer who needs access asks by email. **Never type a password in the form.**

1. Create a cluster at [app.synapsecloud.dev](https://app.synapsecloud.dev) with an address used only for this, such as a `reviewer` alias of your domain, and a new password.
2. Connect a virtual machine that holds nothing of value and reaches no private network: the reviewer can run any command on it. Start the agent as a user without `sudo`.
3. Leave sample data: a command that worked, one that failed with a clear error, and a workflow of two stages. Jobs are deleted after 24 hours, so run them again on the day of the review.
4. Answer the email of the reviewer with the address and the password, then change the password when the review ends.

## Risks of the review

- **Arbitrary commands.** The policy has no rule that names tools that run commands. It forbids helping people get around the safety guardrails or the sandbox of Claude (1.C), and reviewers can read `jobs_run` that way, because it runs without a sandbox outside of Claude. The answer: the machines belong to the user, who installs the agent on each; the tools are marked destructive, so Claude asks first; the description, the page to connect and the documentation say that there is no sandbox. The review can still refuse it or ask for changes.
- **Destructive removal.** `nodes_revoke` cannot be undone. It is marked destructive and its description asks for confirmation.
- **Early software.** Restarting the server asks everyone to connect again, and access ends after 7 days. A reviewer may see that as a failure to sign in.
- **Ownership.** The directory asks for a domain that you own: `synapsecloud.dev`. The support address is in another domain, `actionplatform.io`.
