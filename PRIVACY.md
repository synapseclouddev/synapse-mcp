# Privacy policy

This policy covers synapse-mcp, the library and MCP server published as `synapsecloud-mcp`.

## What it stores

`synapse-mcp login` keeps one token and the address of its server in the keychain of your system, or in `~/.config/synapse-mcp/credentials.json`, which only you can read. Your password is sent to that server to open a session and is not stored. `synapse-mcp logout` deletes the token. Files are read and saved only in the directory you name in `SYNAPSE_MCP_FILES`.

## What it sends

- To the Synapse server you use, by default `https://server.synapsecloud.dev`: your token, your email and password when you sign in, and the commands, variables, modules and input files of the work you ask for. Whoever operates that server can read them.
- To your assistant: what the tools return, such as names of machines, logs and results. The provider of the assistant handles it under its own policy.

The package sends no telemetry and no analytics, and sends nothing to anyone else.

## How long it is kept

The token stays on your machine until you sign out. The server keeps finished jobs and unused modules for a time set by its operator, 24 hours by default.

## Contact

support@actionplatform.io
