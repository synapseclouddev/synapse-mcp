# Privacy policy

This policy covers synapse-mcp, the library and MCP server published as `synapsecloud-mcp`, and the hosted server at `https://mcp.synapsecloud.dev`, which the Claude connector and plugin use.

## The hosted server

- **When you connect**, you sign in and agree in the dashboard, `https://app.synapsecloud.dev`. The hosted server never receives your password: it gets a code that works once, and exchanges it at `https://server.synapsecloud.dev` for a session of its own. A cookie on `mcp.synapsecloud.dev`, for 15 minutes at most, makes sure that you return in the browser you left from.
- **While you are connected**, it keeps that session and digests of the tokens of the assistant, for 7 days at most. On disk, the session is encrypted with a token that only the assistant holds. They are deleted when you disconnect.
- **When the assistant calls a tool**, it passes the commands, variables, modules and inputs to `server.synapsecloud.dev`, and the results back to the assistant. It stores neither.
- **To limit attempts to connect**, it counts them by IP address in memory, over 15 minutes.
- Its log says that something was refused or revoked, without the email, the address, the commands or the results.

- **Errors and timing** go to Sentry, a service of Functional Software, Inc., in the United States, as [error reports](#error-reports) describes. The hosted server also sends the timing of 1 request in 10: the method, the route, such as `POST /mcp`, and how long it took.

The data is not sold, not used for advertising and not used to build profiles. The [privacy policy of Synapse Cloud](https://app.synapsecloud.dev/privacy) says what `server.synapsecloud.dev` keeps, for how long, and what your rights are.

Someone else can run the same software for a server of their own. Without a dashboard, its page asks for the admin token of the cluster, uses it once to open a session and does not store it. Whoever runs that server answers for it.

The rest of this policy covers the package you run yourself, except for what the Synapse server keeps, which is the same in both cases.

## What it stores

`synapse-mcp login` keeps one token and the address of its server in the keychain of your system, or in `~/.config/synapse-mcp/credentials.json`, which only you can read. Your password is sent to that server to open a session and is not stored. `synapse-mcp logout` deletes the token. Input files are read, and results saved, only in the directory you name in `SYNAPSE_MCP_FILES`. Project folders are read where a tool call or `push` names them: the local server reads any folder that you can read, except directories of credentials, unless you limit it with `SYNAPSE_MCP_PROJECTS`. The HTTP transport reads only the folders you name, and the hosted server reads nothing on your computer.

## What it sends

- To the Synapse server you use, by default `https://server.synapsecloud.dev`: your token, your email and password when you sign in, and the commands, variables, modules, input files and project folders of the work you ask for. Files that Git ignores or that look like a secret are left out of a project folder. Whoever operates that server can read them.
- To your assistant: what the tools return, such as names of machines, the email of the owner of the cluster, logs and results, and the join token only when you set `SYNAPSE_MCP_SHOW_JOIN_TOKEN=1`. The provider of the assistant handles it under its own policy.

The package sends no analytics. It reports errors only when you set `SENTRY_DSN`, to the Sentry project of that address, and sends nothing to anyone else.

## Error reports

With `SENTRY_DSN` unset, which is the default, nothing is reported. When it is set, a report has:

- the type of the exception, such as `ValueError`, and for each frame of the stack the file and module of the code, the function and the line number;
- the version of synapse-mcp and of the Sentry SDK, the environment (`SENTRY_ENVIRONMENT`, `production` by default), the time and an identifier of the report;
- with `--transport oauth` only, for 1 request in 10, its method, its route from a fixed list, such as `POST /mcp`, when it started and ended, and identifiers of the trace.

A report never has the message of the exception, the values of variables, source code, commands, logs, names or contents of your files, tokens, keys, request bodies, headers, IP addresses, the name of your machine or anything that identifies you. No session replay and no logs are sent. As with any connection, Sentry sees the IP address that the report comes from.

## How long it is kept

The token of a package you run stays on your machine until you sign out. The Synapse server keeps finished jobs, unused modules and unused project files for a time set by its operator, 24 hours by default.

## Contact

support@actionplatform.io
