import json
import logging

import httpx2
import uvicorn
from mcp.server.auth.handlers.revoke import RevocationHandler
from mcp.server.auth.handlers.token import TokenHandler
from mcp.server.auth.middleware.client_auth import ClientAuthenticator
from mcp.server.auth.settings import AuthSettings
from mcp.server.transport_security import RequestBodyLimitMiddleware, TransportSecuritySettings
from starlette.applications import Starlette
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route, request_response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from synapse_mcp import __version__
from synapse_mcp.client import Client
from synapse_mcp.config import KEY_PREFIX, OAuthConfig
from synapse_mcp.errors import SynapseError
from synapse_mcp.files import Files
from synapse_mcp.http import LOOPBACK
from synapse_mcp.oauth.authorize import Authorize
from synapse_mcp.oauth.clients import RETRY_SECS, SCOPE, Clients
from synapse_mcp.oauth.grants import ACCESS, Grants, refusal
from synapse_mcp.oauth.session import SessionCluster
from synapse_mcp.oauth.state import State
from synapse_mcp.server import create_server
from synapse_mcp.telemetry import Traced

DOCUMENTATION = "https://github.com/synapseclouddev/synapse-mcp/blob/main/docs/setup.md"
ORIGINS = ("https://claude.ai", "https://claude.com")
MAX_FORM = 64 << 10
REFUSED = "Authentication required"


class Explained:
    """Tells in the refusal of an access token when it ended."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        given = Headers(scope=scope).get("authorization", "") if scope["type"] == "http" else ""
        token = given[len("Bearer ") :]

        if not token.startswith(ACCESS):
            await self._app(scope, receive, send)

            return

        start: Message = {}

        async def explain(message: Message) -> None:
            nonlocal start

            if message["type"] == "http.response.start" and message["status"] == 401:
                start = message

                return

            if start:
                reason = refusal(token)
                message = {**message, "body": message["body"].replace(REFUSED.encode(), reason.encode())}

                headers = MutableHeaders(raw=start["headers"])
                headers["www-authenticate"] = headers["www-authenticate"].replace(REFUSED, reason)
                headers["content-length"] = str(len(message["body"]))

                await send(start)
                start = {}

            await send(message)

        await self._app(scope, receive, explain)


def create_app(
    config: OAuthConfig,
    synapse: httpx2.AsyncBaseTransport | None = None,
    documents: httpx2.AsyncBaseTransport | None = None,
) -> Starlette:
    """`synapse` and `documents` replace the network to the Synapse server and to the clients."""

    async def end(session: str) -> None:
        if session.startswith(KEY_PREFIX):
            return

        client = Client(config.url, session, synapse)

        try:
            await client.sign_out()

        except SynapseError:
            logging.getLogger(__name__).warning("a revoked session could not be ended on the server")

        finally:
            await client.aclose()

    clients = Clients(config.clients, documents)
    grants = Grants(clients, config.resource, end, State(config.state))
    authorize = Authorize(grants, config, synapse)
    authenticator = ClientAuthenticator(grants)
    tokens = TokenHandler(grants, authenticator)

    server = create_server(
        SessionCluster(config.url, grants, synapse),
        Files(None),
        token_verifier=grants,
        auth=AuthSettings.model_validate(
            {
                "issuer_url": config.issuer,
                "resource_server_url": config.resource,
                "required_scopes": [SCOPE],
                "scopes_supported": [SCOPE],
                "validate_token_resource": True,
            }
        ),
    )

    names = (*LOOPBACK, httpx2.URL(config.issuer).host)

    app = server.streamable_http_app(
        host=config.host,
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            allowed_hosts=[host for name in names for host in (name, f"{name}:*")],
            allowed_origins=list(ORIGINS),
        ),
    )

    metadata = {
        "issuer": config.issuer,
        "authorization_endpoint": f"{config.issuer}/authorize",
        "token_endpoint": f"{config.issuer}/token",
        "revocation_endpoint": f"{config.issuer}/revoke",
        "scopes_supported": [SCOPE],
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "code_challenge_methods_supported": ["S256"],
        "client_id_metadata_document_supported": True,
        "authorization_response_iss_parameter_supported": True,
        "service_documentation": DOCUMENTATION,
    }

    async def describe(_: Request) -> JSONResponse:
        return JSONResponse(metadata)

    async def about(_: Request) -> JSONResponse:
        return JSONResponse({"service": "synapse-mcp", "version": __version__, "mcp": config.resource})

    async def token(request: Request) -> Response:
        """Answers 503, and not that the client is unknown, which makes it drop its tokens."""
        form = await request.form()
        address = str(form.get("client_id", ""))

        if address in config.clients and await clients.get(address) is None:
            return JSONResponse(
                {"error": "temporarily_unavailable"},
                503,
                {"Cache-Control": "no-store", "Retry-After": str(RETRY_SECS)},
            )

        response: Response = await tokens.handle(request)

        if form.get("grant_type") == "refresh_token" and response.status_code == 400:
            answer = json.loads(bytes(response.body))

            if answer["error"] == "invalid_grant":
                answer["error_description"] = refusal(str(form.get("refresh_token", "")))

                return JSONResponse(answer, 400, {"Cache-Control": "no-store", "Pragma": "no-cache"})

        return response

    handlers = (
        ("/authorize", authorize.handle, ["GET", "POST"]),
        ("/connect/{request}", authorize.describe, ["GET"]),
        ("/connected", authorize.finish, ["GET"]),
        ("/token", token, ["POST"]),
        ("/revoke", RevocationHandler(grants, authenticator).handle, ["POST"]),
        ("/.well-known/oauth-authorization-server", describe, ["GET"]),
        ("/", about, ["GET"]),
    )

    for path, handler, methods in handlers:
        endpoint = RequestBodyLimitMiddleware(request_response(handler), MAX_FORM)
        app.router.routes.append(Route(path, endpoint=endpoint, methods=methods))

    app.add_middleware(Explained)

    return app


def serve(config: OAuthConfig) -> None:
    uvicorn.run(
        Traced(create_app(config)),
        host=config.host,
        port=config.port,
        log_level="warning",
        proxy_headers=False,
        server_header=False,
    )
