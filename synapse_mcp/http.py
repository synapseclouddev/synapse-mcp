import hmac

import uvicorn
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from synapse_mcp.config import HttpConfig

LOOPBACK = ("127.0.0.1", "localhost", "[::1]")


class BearerGate:
    """Refuses every request without the token of this server."""

    def __init__(self, app: ASGIApp, token: str) -> None:
        self._app = app
        self._expected = f"Bearer {token}".encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan" or (scope["type"] == "http" and self._allowed(scope)):
            await self._app(scope, receive, send)

            return

        refusal = PlainTextResponse("a bearer token is required", 401, {"WWW-Authenticate": "Bearer"})

        await refusal(scope, receive, send)

    def _allowed(self, scope: Scope) -> bool:
        given = Headers(scope=scope).getlist("authorization")

        return len(given) == 1 and hmac.compare_digest(given[0].encode("latin-1"), self._expected)


def create_app(server: MCPServer, config: HttpConfig) -> ASGIApp:
    names = (*LOOPBACK, *config.allowed_hosts)
    hosts = [host for name in names for host in (name, f"{name}:*")]

    app = server.streamable_http_app(
        host=config.host,
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(allowed_hosts=hosts),
    )

    return BearerGate(app, config.token)


def serve(server: MCPServer, config: HttpConfig) -> None:
    uvicorn.run(create_app(server, config), host=config.host, port=config.port, log_level="warning")
