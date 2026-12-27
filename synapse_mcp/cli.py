import argparse
import os
import sys

from synapse_mcp import __version__, account
from synapse_mcp.cluster import Cluster
from synapse_mcp.config import read_config, read_http_config, read_oauth_config
from synapse_mcp.errors import ConfigError
from synapse_mcp.files import Files
from synapse_mcp.http import serve
from synapse_mcp.oauth import app as oauth
from synapse_mcp.server import create_server
from synapse_mcp.store import Store
from synapse_mcp.tools.common import Containers


def main() -> None:
    if sys.argv[1:2] and sys.argv[1] in account.COMMANDS:
        account.run(sys.argv[1:])

        return

    parser = argparse.ArgumentParser(
        prog="synapse-mcp",
        description="MCP server for a Synapse cluster. Sign in with `synapse-mcp login [url]`, "
        "or set SYNAPSE_URL and SYNAPSE_TOKEN. Other commands: logout, join-token, push.",
    )
    parser.add_argument("--transport", choices=["stdio", "http", "oauth"], default="stdio")
    parser.add_argument("--host", help="address of the http and oauth transports, 127.0.0.1 by default")
    parser.add_argument("--port", type=int, help="port of the http and oauth transports, 8765 by default")
    parser.add_argument("--version", action="version", version=__version__)

    options = parser.parse_args()

    try:
        if options.transport == "oauth":
            oauth.serve(read_oauth_config(os.environ, options.host, options.port))

            return

        config = read_config(os.environ, Store(os.environ).load)
        http = None

        if options.transport == "http":
            http = read_http_config(os.environ, options.host, options.port, config.token)

    except ConfigError as error:
        print(f"synapse-mcp: {error}", file=sys.stderr)
        sys.exit(2)

    server = create_server(
        Cluster(config.url, config.token),
        Files(config.files, config.projects),
        show_join_token=config.show_join_token,
        containers=Containers(config.image, config.outside_containers),
    )

    if http:
        serve(server, http)

    else:
        server.run("stdio")
