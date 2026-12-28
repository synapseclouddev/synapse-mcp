# Set up an assistant

[Claude on the web](#claude-on-the-web) needs only a cluster. Every other guide needs [uv](https://docs.astral.sh/uv/) and a cluster. The files are in [`examples/`](../examples).

Sign in once, with the email and password of the cluster:

```bash
uvx synapsecloud-mcp login
```

It signs in to `https://server.synapsecloud.dev`. For a server of your own, see [Your own server](#your-own-server).

The files of this guide then hold no token and no address. To create a cluster first, run `synapse token --server http://127.0.0.1:7878 --email you@example.com`.

- They run the published package `synapsecloud-mcp`. To use a clone, replace the arguments with `--from`, its absolute path and `synapse-mcp`.
- A login is read when the server starts. After a new login, restart the assistant.
- The assistant can send any folder that you can read as a project. To limit it to some, add an `env` object to the server with `SYNAPSE_MCP_PROJECTS` set to their absolute paths. See [Project folders](https://github.com/synapseclouddev/synapse-mcp/blob/main/README.md#project-folders).
- To let the assistant read inputs and save results, add an `env` object to the server with `SYNAPSE_MCP_FILES` set to the absolute path of a directory. Create an empty one for this. Do not use your home, a project or a directory that holds keys or settings: tools can send any file in it to the cluster and add new ones.
- Leave approvals on for the tools that run commands or revoke machines.
- To add a machine, ask the assistant for the commands and run `uvx synapsecloud-mcp join-token` for the secret. Read [the risk](../README.md#machines) before you let a tool return it.

Where there is no login, such as in a container, set the variables in the environment of the server. They replace the login:

```bash
export SYNAPSE_URL=https://server.synapsecloud.dev
export SYNAPSE_TOKEN=syn_admin_...
```

Then ask "list my Synapse nodes" to check the connection.

## Claude on the web

The hosted server, `https://mcp.synapsecloud.dev/mcp`, works in Claude on the web, in Claude Desktop and in the mobile apps. You need an account on [Synapse Cloud](https://app.synapsecloud.dev), with a machine connected.

On a Free, Pro or Max plan:

1. Open [claude.ai/customize/connectors](https://claude.ai/customize/connectors).
2. Choose **+**, then **Add custom connector**.
3. Type the name `Synapse` and the address `https://mcp.synapsecloud.dev/mcp`, exactly like this. Leave the client ID and the client secret empty.
4. Choose **Add**, then **Connect**.
5. The dashboard opens at `app.synapsecloud.dev`. Sign in if it asks you to, check the application and the account it names, and choose **Continue**. You return to Claude already connected.
6. In a conversation, choose **+**, **Connectors** and turn on **Synapse**. Ask "list my Synapse machines".

On a Team or Enterprise plan, an owner first adds the same address in **Organization settings**, **Connectors**. Then each person connects with their own account and reaches only their own cluster.

- Leave the tools that run commands or change machines on **Needs approval**, and read each command before you allow it.
- Access ends after 7 days, when you disconnect or when you change your password. Choose **Connect** again. Until then the assistant renews it alone every 15 minutes, also after an update of the hosted server, and a refusal says when the access ended.
- Choose **Continue** only when you started the connection yourself. It gives the application control of the machines of your cluster.
- To end every session at once, change the password in the dashboard.
- The hosted server reaches only clusters on `server.synapsecloud.dev`. For another, see [Your own server](#your-own-server).

Reference: [Custom connectors](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp).

## Your own server

No account on Synapse Cloud is needed in either way.

**On your computer.** The assistant starts `synapsecloud-mcp`, which reaches the server directly. Sign in with the admin token that `synapse token` printed, or that the **This machine** screen of the Synapse application copies:

```bash
uvx synapsecloud-mcp login http://127.0.0.1:7878 --token
```

Then follow the guide of your assistant below. The same command takes the address of a server on another machine.

**As a connector for Claude on the web.** Claude connects from the internet, so both parts need care:

1. Run the [server with OAuth](../README.md#hosted-server-with-oauth) next to your Synapse server, with `SYNAPSE_URL` and `SYNAPSE_MCP_PUBLIC_URL`. Your Synapse server must be 0.12.0 or newer and can stay on the private network.
2. Put a proxy with TLS in front of the public address, such as `https://mcp.example.com`.
3. With a dashboard of your own, set `SYNAPSE_MCP_DASHBOARD` here to its address, and `SYNAPSE_MCP=https://mcp.example.com` in the dashboard.
4. Add `https://mcp.example.com/mcp` as a custom connector, as in [Claude on the web](#claude-on-the-web).

Without a dashboard, **Connect** opens a page of your server that asks for the admin token of the cluster. Check that the address is yours before you paste it. The token opens a session once and is not stored.

## Claude Code

The plugin brings the hosted server and the skills. Install it, then run `/mcp` and authenticate:

```
/plugin install synapsecloud --marketplace synapseclouddev/synapse-mcp
```

To run the server on your computer in place of that, sign in as above.

Copy [`claude-code.json`](../examples/claude-code.json) to `.mcp.json` at the root of a project. It holds no secret and can be shared, and passes `SYNAPSE_URL` and `SYNAPSE_TOKEN` from the shell when they are set. Run `/mcp` to see the server.

For all your projects, use the command:

```bash
claude mcp add --scope user --transport stdio synapse -- uvx synapsecloud-mcp
```

Reference: [Claude Code MCP](https://code.claude.com/docs/en/mcp).

## Claude Desktop

1. Open **Settings**, **Developer**, **Edit Config**.
2. Merge [`claude-desktop.json`](../examples/claude-desktop.json) into the file.
3. Quit the application completely and open it again.

| System | File |
|---|---|
| macOS | `~/Library/Application Support/Claude/claude_desktop_config.json` |
| Windows | `%APPDATA%\Claude\claude_desktop_config.json` |
| Linux | `~/.config/Claude/claude_desktop_config.json` |

If the server does not start, use the full path that `which uvx` prints as `command`.

Reference: [Connect to local MCP servers](https://modelcontextprotocol.io/docs/develop/connect-local-servers).

## OpenAI Codex CLI

Add [`codex.toml`](../examples/codex.toml) to `~/.codex/config.toml`. `env_vars` passes both variables from the shell when they are set, and `default_tools_approval_mode = "writes"` asks before every tool that is not read only.

Reference: [Codex MCP](https://developers.openai.com/codex/mcp).

## ChatGPT

ChatGPT connects only to remote servers, with OAuth or without authentication. It cannot send a fixed bearer token, so it cannot use the HTTP transport directly. **Do not publish this server without authentication to work around that**: anyone who finds the address could run commands on your machines.

Use the [Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels) of OpenAI. Its client runs on your machine, connects outward and adds the token on the way to the local server:

1. Create a tunnel in the OpenAI Platform, associated with your ChatGPT workspace, and a runtime key for it. Install [`tunnel-client`](https://github.com/openai/tunnel-client).
2. Start this server:

   ```bash
   export SYNAPSE_MCP_TOKEN=$(openssl rand -hex 32)

   uvx synapsecloud-mcp --transport http
   ```

3. In another terminal, with the same `SYNAPSE_MCP_TOKEN`, run [`chatgpt-tunnel.sh`](../examples/chatgpt-tunnel.sh):

   ```bash
   export SYNAPSE_MCP_TOKEN=... TUNNEL_ID=tunnel_... CONTROL_PLANE_API_KEY=sk-...

   ./examples/chatgpt-tunnel.sh
   ```

4. In [ChatGPT Plugins](https://chatgpt.com/plugins), choose **Add custom MCP server**, then **Tunnel**, and pick the tunnel. Choose **No authentication**: access is controlled by the tunnel and its workspace. Create the plugin and install it.

Everyone in the workspace who can use the tunnel can run commands on your machines. ChatGPT asks before tools that are not read only.

The other way is a gateway of yours with HTTPS and OAuth that checks the person and then sends `SYNAPSE_MCP_TOKEN` to this server.

Reference: [Add a custom MCP server](https://developers.openai.com/api/docs/guides/developer-mode).

## Gemini CLI

Merge [`gemini-cli.json`](../examples/gemini-cli.json) into `~/.gemini/settings.json`, or `.gemini/settings.json` in a project. To use the variables in place of a login, list them in `env`: the CLI removes others whose names look like secrets. Keep `trust` as `false`, because `true` skips every confirmation.

Reference: [MCP servers with Gemini CLI](https://geminicli.com/docs/tools/mcp-server/).

## Cursor

Copy [`cursor.json`](../examples/cursor.json) to `~/.cursor/mcp.json`, or `.cursor/mcp.json` in a project. It uses your login.

The documentation at cursor.com now redirects to docs.grok.com, where the product is called Grok Build. The files keep the name `.cursor`.

Reference: [Cursor MCP](https://cursor.com/docs/mcp).

## VS Code

Copy [`vscode.json`](../examples/vscode.json) to `.mcp.json` at the root of the workspace. It uses your login, and passes `SYNAPSE_URL` and `SYNAPSE_TOKEN` from the environment of VS Code when they are set. The file for Claude Code has the same format.

Setups that still use `.vscode/mcp.json` can take [`vscode-legacy.json`](../examples/vscode-legacy.json). VS Code has deprecated that format and plans to remove it in February 2027.

Reference: [MCP configuration](https://code.visualstudio.com/docs/agents/reference/mcp-configuration).

## Skills

Copy the directories inside [`skills/`](../skills) to where your assistant looks for them:

| Assistant | For you | For a project |
|---|---|---|
| Claude Code | `~/.claude/skills/` | `.claude/skills/` |
| Codex CLI, Gemini CLI, Cursor | `~/.agents/skills/` | `.agents/skills/` |

```bash
mkdir -p ~/.agents/skills
cp -R skills/* ~/.agents/skills/
```

## Problems

| Message | Fix |
|---|---|
| `there is no login` | Run `synapse-mcp login` with the `uvx` command above, as the user that runs the assistant |
| `not the address of the stored login` | Remove `SYNAPSE_URL`, or sign in to that address |
| `the session ended` | Sign in again and restart the assistant. On the hosted server, connect Synapse again in the settings |
| `This request was used, is too old or was started in another browser` | Choose **Connect** again and finish in the same browser within 15 minutes |
| `This Synapse server cannot connect applications` | Update your Synapse server to 0.12.0 or newer |
| `This cluster has no owner` | Run `synapse token --server ... --token ... --email you@example.com` on it |
| `This application is not known here` | The hosted server accepts Claude and Claude Code. Leave the client ID of the connector empty |
| `Too many attempts` | Wait 15 minutes. Connecting is limited by address |
| `SYNAPSE_TOKEN holds a placeholder` | The assistant does not replace variables in this file. Check the format of its guide |
| `SYNAPSE_TOKEN is a join token` | Use the admin token, `syn_admin_...` |
| `handles secrets: run it in a terminal` | Run the `login` and `join-token` commands yourself, not through the assistant |
| `server answered 401` | The token is wrong, or its session ended |
| `this server has no cluster with this token` | Create the cluster with `synapse token --server` and the same address, or point `SYNAPSE_URL` to the server that has it |
| `cannot reach` | Check `SYNAPSE_URL` and that the server is running |
| `server answered 403` | The key of an application cannot manage machines. Use the login of the owner |
| `this request key was used for something else` | Give the new work a new `request_key` |
| A timeout on the first start | `uvx` is installing the package. Run the command once in a terminal |
| The tools disappear after a week | A session lasts 7 days. Sign in again and restart the assistant |
| The assistant lists no machines | No machine is connected to this cluster. Follow [Add machines](https://github.com/synapseclouddev/synapse/blob/master/docs/tutorial-add-machines.md) |
| A task stays `pending` | Ask the assistant what each machine lacks. A machine can be drained, busy or offline |

To see whether the server itself answers, run `curl` with its address. It returns JSON that names `synapse-server` and its version. For machines, tasks and containers, see the [troubleshooting by symptom](https://github.com/synapseclouddev/synapse/blob/master/docs/troubleshooting.md) of Synapse.
