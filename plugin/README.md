# Synapse Cloud

Run work on your own machines from a conversation. This plugin connects to the hosted Synapse MCP server and adds three skills that run a job, run a workflow and find out why a job failed.

It needs a [Synapse Cloud](https://app.synapsecloud.dev) cluster with at least one machine connected.

## Install

```
/plugin install synapsecloud --marketplace synapseclouddev/synapse-mcp
```

Then run `/mcp`, choose **synapse** and **Authenticate**. The browser opens a page of `mcp.synapsecloud.dev` where you sign in with the email and password of your cluster. Access ends after 7 days: authenticate again then.

## Use

- "Which of my Synapse machines are online, and how busy are they?"
- "Run `df -h` on my Linux machine and tell me which disk is almost full."
- "Run the tests of github.com/you/web in four shards, then a report."
- "Why did my last job fail?"

| Skill | What it does |
|---|---|
| `synapse-run-job` | Runs one command, container or WebAssembly module and brings back its log |
| `synapse-run-workflow` | Runs steps that depend on each other, with shards |
| `synapse-diagnose-job` | Finds why a job failed, waits or was refused |

## Security

Commands run on your machines **without a sandbox**, with the permissions of the user that started each agent. Keep the approval of tool calls on, and read each command before you allow it. Only the cluster you signed in to can be reached.

## Privacy and support

The plugin sends the work you ask for to `mcp.synapsecloud.dev`. See the [privacy policy](https://github.com/synapseclouddev/synapse-mcp/blob/main/PRIVACY.md). Write to support@actionplatform.io for help.
