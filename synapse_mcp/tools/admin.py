from typing import Annotated, Any

from mcp.server import MCPServer
from pydantic import Field

from synapse_mcp.cluster import NODE_KEY, Cluster
from synapse_mcp.models import ToolName
from synapse_mcp.tools import tool
from synapse_mcp.tools.common import DRAIN, INSTALL, READ, REVOKE

NodeKey = Annotated[str, Field(pattern=NODE_KEY, description="key of the machine, from nodes_list")]


def register(server: MCPServer, cluster: Cluster, show_join_token: bool) -> None:
    @tool(server, "Read the cluster", READ)
    async def cluster_get() -> dict[str, Any]:
        """Read the address and owner of the cluster, its use and its limits. Times are in seconds.

        With the key of an application, `application` has the limits that the owner gave it and its use today.
        """
        return dict(await cluster.details())

    @tool(server, "Show how to add a machine", READ)
    async def nodes_add() -> dict[str, Any]:
        """Read the commands that add a machine to the cluster. They run on the new machine.

        The join token is a secret. When join_token_included is false, the user gets it by running
        `synapsecloud-mcp join-token` in a terminal: do not ask them to paste it here.
        """
        return dict(await cluster.add_machine(show_join_token=show_join_token))

    @tool(server, "Drain a machine", DRAIN)
    async def nodes_drain(key: NodeKey) -> dict[str, Any]:
        """Give a machine no new work, for maintenance. nodes_resume undoes it."""
        await cluster.drain(key)

        return {"key": key, "drained": True}

    @tool(server, "Resume a machine", DRAIN)
    async def nodes_resume(key: NodeKey) -> dict[str, Any]:
        """Give work to a drained machine again."""
        await cluster.resume(key)

        return {"key": key, "drained": False}

    @tool(server, "Install a tool on a machine", INSTALL)
    async def nodes_install(
        key: NodeKey,
        name: Annotated[ToolName, Field(description="Tool to install, from installable of nodes_list")],
    ) -> dict[str, Any]:
        """Install a missing tool on a machine with winget or apt. It changes that computer.

        Confirm the machine and the tool with the user before you call this, and never call it just because a
        job was refused. Only the owner of the cluster may. Returns at once: follow `installs` in nodes_list.
        """
        await cluster.install(key, name)

        return {"key": key, "name": name, "asked": True}

    @tool(server, "Revoke a machine", REVOKE)
    async def nodes_revoke(key: NodeKey) -> dict[str, Any]:
        """Remove a machine for good. This cannot be undone.

        Its key is never admitted again. Use nodes_drain for maintenance. Confirm the name and key of the
        machine with the user before you call this.
        """
        await cluster.revoke(key)

        return {"key": key, "revoked": True}
