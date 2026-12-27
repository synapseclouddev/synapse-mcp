# Synapse Cloud

Run work on your own machines from a conversation. This plugin connects to the hosted Synapse server and adds three skills that run a job, run a workflow and find out why a job failed.

It needs a [Synapse Cloud](https://app.synapsecloud.dev) cluster with at least one machine connected.

## Connect

Choose to authenticate **synapse** when the assistant asks. The browser opens the dashboard of Synapse Cloud: sign in if it asks you to, and choose **Continue**. Access ends after 7 days, and then you connect again.

## Use

- "Which of my Synapse machines are online, and how busy are they?"
- "Tell me which disk of my Linux machine is almost full."
- "Run the tests of my project in four shards, then a report."
- "Why did my last job fail?"

| Skill | What it does |
|---|---|
| `synapse-run-job` | Runs one command, container or WebAssembly module and brings back its log |
| `synapse-run-workflow` | Runs steps that depend on each other, with shards |
| `synapse-diagnose-job` | Finds why a job failed, waits or was refused |

## Security

Commands run on your machines **without a sandbox**, with the permissions of the user that started Synapse on each. Keep the approval of tool calls on, and read each command before you allow it. Only the cluster of the account you connected can be reached.

## Privacy and support

The plugin sends the work you ask for to the hosted Synapse server. See the [privacy policy](https://github.com/synapseclouddev/synapse-mcp/blob/main/PRIVACY.md) and write to [support](mailto:support@actionplatform.io) for help.
