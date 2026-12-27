#!/bin/sh
set -eu

: "${TUNNEL_ID:?set it to the id of your tunnel}"
: "${CONTROL_PLANE_API_KEY:?set it to the runtime key of the tunnel}"
: "${SYNAPSE_MCP_TOKEN:?set it to the token of the HTTP transport}"

export SYNAPSE_MCP_AUTHORIZATION="Bearer $SYNAPSE_MCP_TOKEN"
export MCP_EXTRA_HEADERS="Authorization: env:SYNAPSE_MCP_AUTHORIZATION"
export MCP_DISCOVERY_EXTRA_HEADERS="$MCP_EXTRA_HEADERS"

tunnel-client init \
  --sample sample_mcp_stdio_local \
  --profile synapse \
  --tunnel-id "$TUNNEL_ID" \
  --mcp-server-url "http://127.0.0.1:${SYNAPSE_MCP_PORT:-8765}/mcp"

tunnel-client doctor --profile synapse --explain

exec tunnel-client run --profile synapse
