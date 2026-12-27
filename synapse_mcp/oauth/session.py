from typing import Any

import httpx2
from mcp.server.auth.middleware.auth_context import get_access_token

from synapse_mcp.client import Client
from synapse_mcp.cluster import Cluster
from synapse_mcp.config import KEY_PREFIX
from synapse_mcp.errors import ServerError
from synapse_mcp.oauth.grants import Grants
from synapse_mcp.oauth.limits import Attempts

CALLS = 600
CALLS_WINDOW = 60
SIGNED_OUT = "the session ended: connect Synapse again in the settings of the assistant"


class SessionClient(Client):
    """Sends each request with the Synapse session of whoever made the call, and has none of its own."""

    def __init__(self, url: str, grants: Grants, transport: httpx2.AsyncBaseTransport | None) -> None:
        super().__init__(url, None, transport)

        self._grants = grants
        self._calls = Attempts(CALLS, CALLS_WINDOW)

    def application(self) -> str:
        token = get_access_token()
        session = self._grants.session(token.subject) if token else None

        return session if session and session.startswith(KEY_PREFIX) else ""

    async def _send(self, method: str, path: str, limit: int, options: dict[str, Any]) -> tuple[int, bytes]:
        token = get_access_token()
        key = token.subject if token else None
        session = self._grants.session(key)

        if key is None or session is None:
            raise ServerError(401, SIGNED_OUT)

        if not self._calls.take(key):
            raise ServerError(429, "too many requests, wait a minute")

        headers = {**options.get("headers", {}), "Authorization": f"Bearer {session}"}
        status, body = await super()._send(method, path, limit, {**options, "headers": headers})

        if status == 401:
            self._grants.forget(key)

            raise ServerError(401, SIGNED_OUT)

        return status, body

    def _reason(self, status: int, body: bytes) -> str:
        token = get_access_token()
        session = self._grants.session(token.subject) if token else None

        return super()._reason(status, body.replace(session.encode(), b"[token]") if session else body)


class SessionCluster(Cluster):
    """The cluster of whoever made the call."""

    def __init__(self, url: str, grants: Grants, transport: httpx2.AsyncBaseTransport | None = None) -> None:
        self.url = url
        self._client = SessionClient(url, grants, transport)
