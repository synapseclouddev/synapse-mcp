import json
import time
from collections.abc import Callable, Iterable
from typing import Any
from urllib.parse import urlsplit

import anyio
import httpx2
from mcp.shared.auth import OAuthClientInformationFull
from pydantic import AnyUrl, ValidationError

from synapse_mcp.config import is_loopback

SCOPE = "synapse"
MAX_DOCUMENT = 16 << 10
FRESH_SECS = 300
STALE_SECS = 24 * 3600
RETRY_SECS = 10


class Clients:
    """The applications that may ask for access, by the address of their Client ID Metadata Document.

    Only the listed addresses are ever fetched, so a request cannot make this server call another one.
    """

    def __init__(
        self,
        trusted: Iterable[str],
        transport: httpx2.AsyncBaseTransport | None = None,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self._locks = {address: anyio.Lock() for address in trusted}
        self._transport = transport
        self._now = now
        self._held: dict[str, tuple[float, OAuthClientInformationFull]] = {}
        self._failed: dict[str, float] = {}

    async def get(self, address: str) -> OAuthClientInformationFull | None:
        lock = self._locks.get(address)

        if lock is None:
            return None

        async with lock:
            read, client = self._held.get(address, (0.0, None))

            if client and self._now() - read < FRESH_SECS:
                return client

            if self._now() - self._failed.get(address, float("-inf")) >= RETRY_SECS:
                if fetched := await self._fetch(address):
                    self._held[address] = (self._now(), fetched)

                    return fetched

                self._failed[address] = self._now()

            return client if self._now() - read < STALE_SECS else None

    async def _fetch(self, address: str) -> OAuthClientInformationFull | None:
        try:
            async with (
                httpx2.AsyncClient(timeout=5, follow_redirects=False, transport=self._transport) as http,
                http.stream("GET", address, headers={"Accept": "application/json"}) as response,
            ):
                if response.status_code != 200:
                    return None

                body = bytearray()

                async for chunk in response.aiter_bytes():
                    body += chunk

                    if len(body) > MAX_DOCUMENT:
                        return None

            return read_document(address, json.loads(body))

        except (httpx2.HTTPError, ValueError):
            return None


def read_document(address: str, document: Any) -> OAuthClientInformationFull | None:
    if not isinstance(document, dict) or document.get("client_id") != address:
        return None

    addresses = document.get("redirect_uris")

    if document.get("token_endpoint_auth_method") != "none" or not isinstance(addresses, list):
        return None

    if not addresses or not all(isinstance(it, str) and safe_redirect(it) for it in addresses):
        return None

    try:
        return OAuthClientInformationFull(
            client_id=address,
            client_name=str(document.get("client_name") or "An application")[:100],
            redirect_uris=[AnyUrl(it) for it in addresses],
            token_endpoint_auth_method="none",  # noqa: S106
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
            scope=SCOPE,
        )

    except ValidationError:
        return None


def safe_redirect(address: str) -> bool:
    """HTTPS, or the machine of the person."""
    try:
        parts = urlsplit(address)
        host = parts.hostname or ""

    except ValueError:
        return False

    if not host or parts.username or parts.password or parts.fragment or not address.isprintable():
        return False

    return parts.scheme == "https" or (parts.scheme == "http" and is_loopback(host))


def allows_redirect(client: OAuthClientInformationFull, address: str) -> bool:
    """Exact match. On the machine of the person the port is free, as native applications need (RFC 8252)."""
    if not safe_redirect(address):
        return False

    known = [str(uri) for uri in client.redirect_uris or []]

    return address in known or any(_same_but_port(address, it) for it in known)


def _same_but_port(address: str, known: str) -> bool:
    given, wanted = urlsplit(address), urlsplit(known)

    if given.scheme != "http" or wanted.scheme != "http" or not is_loopback(given.hostname or ""):
        return False

    return (given.hostname, given.path, given.query) == (wanted.hostname, wanted.path, wanted.query)
