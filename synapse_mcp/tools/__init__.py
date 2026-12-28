from collections.abc import Awaitable, Callable
from functools import wraps
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from synapse_mcp.errors import SynapseError

Function = Callable[..., Awaitable[Any]]


def tool(server: MCPServer, title: str, annotations: ToolAnnotations) -> Callable[[Function], Function]:
    """Registers a tool whose library errors reach the assistant with their text."""

    def register(function: Function) -> Function:
        @wraps(function)
        async def reported(*args: Any, **kwargs: Any) -> Any:
            try:
                return await function(*args, **kwargs)

            except SynapseError as error:
                raise ToolError(str(error)) from None

        server.tool(title=title, annotations=annotations, structured_output=False)(reported)

        return function

    return register
