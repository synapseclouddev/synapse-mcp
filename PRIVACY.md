# Privacy policy

This policy covers synapse-mcp, the library and MCP server published as `synapsecloud-mcp`, and the hosted server at `https://mcp.synapsecloud.dev`, which the Claude connector and plugin use.

## The hosted server

- **When you connect**, you sign in and agree in the dashboard, `https://app.synapsecloud.dev`. The hosted server never receives your password: it gets a code that works once, and exchanges it at `https://server.synapsecloud.dev` for a session of its own. A cookie on `mcp.synapsecloud.dev`, for 15 minutes at most, makes sure that you return in the browser you left from.
- **While you are connected**, it keeps that session and digests of the tokens of the assistant in memory, for 7 days at most. They are gone when you disconnect or when the server restarts.
- **When the assistant calls a tool**, it passes the commands, variables, modules and inputs to `server.synapsecloud.dev`, and the results back to the assistant. It stores neither.
- **To limit attempts to connect**, it counts them by IP address in memory, over 15 minutes.
- Its log says that something was refused or revoked, without the email, the address, the commands or the results.

The data is not sold, not used for advertising and not used to build profiles. The [privacy policy of Synapse Cloud](https://app.synapsecloud.dev/privacy) says what `server.synapsecloud.dev` keeps, for how long, and what your rights are.

Someone else can run the same software for a server of their own. Without a dashboard, its page asks for the admin token of the cluster, uses it once to open a session and does not store it. Whoever runs that server answers for it.

The rest of this policy covers the package you run yourself, except for what the Synapse server keeps, which is the same in both cases.

## What it stores

`synapse-mcp login` keeps one token and the address of its server in the keychain of your system, or in `~/.config/synapse-mcp/credentials.json`, which only you can read. Your password is sent to that server to open a session and is not stored. `synapse-mcp logout` deletes the token. Files are read and saved only in the directory you name in `SYNAPSE_MCP_FILES`, and read in the folders you name in `SYNAPSE_MCP_PROJECTS` or give to `push`.

## What it sends

- To the Synapse server you use, by default `https://server.synapsecloud.dev`: your token, your email and password when you sign in, and the commands, variables, modules, input files and project folders of the work you ask for. Files that Git ignores or that look like a secret are left out of a project folder. Whoever operates that server can read them.
- To your assistant: what the tools return, such as names of machines, the email of the owner of the cluster, logs and results, and the join token only when you set `SYNAPSE_MCP_SHOW_JOIN_TOKEN=1`. The provider of the assistant handles it under its own policy.

The package sends no telemetry and no analytics, and sends nothing to anyone else.

## How long it is kept

The token of a package you run stays on your machine until you sign out. The Synapse server keeps finished jobs, unused modules and unused project files for a time set by its operator, 24 hours by default.

## Contact

support@actionplatform.io
