import hashlib
import hmac
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import cast

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    TokenError,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl

from synapse_mcp.oauth.clients import SCOPE, Clients

CODE_SECS = 60
ACCESS_SECS = 15 * 60
SESSION_SECS = 7 * 24 * 3600
MAX_GRANTS = 10_000
MAX_ACCESS = 20

CODE = "syn_mcp_code_"
ACCESS = "syn_mcp_access_"
REFRESH = "syn_mcp_refresh_"  # noqa: S105

logger = logging.getLogger(__name__)


@dataclass(eq=False)
class Grant:
    """What one person allowed one application, with the Synapse session it acts with."""

    client_id: str
    session: str = field(repr=False)
    challenge: str = field(repr=False)
    redirect_uri: str
    code: str = field(repr=False)
    code_expires: float
    expires: float
    refresh: str = field(default="", repr=False)
    access: dict[str, float] = field(default_factory=dict, repr=False)

    @property
    def deadline(self) -> float:
        return self.expires if self.refresh else self.code_expires


class Grants(OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]):
    """Issues and checks tokens. It lives in memory and holds digests of tokens, never the tokens.

    `end` closes the Synapse session of a grant that was revoked.
    """

    def __init__(
        self,
        clients: Clients,
        resource: str,
        end: Callable[[str], Awaitable[None]],
    ) -> None:
        self._clients = clients
        self._resource = resource
        self._end = end
        self._grants: dict[str, Grant] = {}

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        raise NotImplementedError

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        raise NotImplementedError

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        return await self._clients.get(client_id)

    def full(self) -> bool:
        if len(self._grants) >= MAX_GRANTS:
            now = time.time()
            self._grants = {key: grant for key, grant in self._grants.items() if grant.deadline > now}

        return len(self._grants) >= MAX_GRANTS

    def open(self, client_id: str, session: str, challenge: str, redirect_uri: str) -> str:
        """Returns the authorization code of a new grant."""
        key = secrets.token_hex(16)
        code, digest = _create(CODE, key)
        now = time.time()

        self._grants[key] = Grant(
            client_id=client_id,
            session=session,
            challenge=challenge,
            redirect_uri=redirect_uri,
            code=digest,
            code_expires=now + CODE_SECS,
            expires=now + SESSION_SECS,
        )

        return code

    def session(self, key: str | None) -> str | None:
        grant = self._live(key or "")

        return grant.session if grant else None

    def forget(self, key: str) -> None:
        self._grants.pop(key, None)

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        key = _key(CODE, authorization_code)
        grant = self._of(client, key)

        if grant is None or not _same(authorization_code, grant.code):
            return None

        if grant.refresh:
            await self._revoke(key, "an authorization code was used twice")

            return None

        return AuthorizationCode(
            code=authorization_code,
            scopes=[SCOPE],
            expires_at=grant.code_expires,
            client_id=grant.client_id,
            code_challenge=grant.challenge,
            redirect_uri=AnyUrl(grant.redirect_uri),
            redirect_uri_provided_explicitly=True,
            resource=self._resource,
            subject=key,
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        key = _key(CODE, authorization_code.code)
        grant = self._of(client, key)

        if grant is None or grant.refresh:
            raise TokenError("invalid_grant", "authorization code does not exist")

        return self._issue(key, grant)

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        key = _key(REFRESH, refresh_token)
        grant = self._of(client, key)

        if grant is None or not grant.refresh:
            return None

        if not _same(refresh_token, grant.refresh):
            await self._revoke(key, "a refresh token was used twice")

            return None

        return RefreshToken(
            token=refresh_token,
            client_id=grant.client_id,
            scopes=[SCOPE],
            expires_at=int(grant.expires),
            resource=self._resource,
            subject=key,
        )

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: RefreshToken,
        scopes: list[str],  # noqa: ARG002
    ) -> OAuthToken:
        key = _key(REFRESH, refresh_token.token)
        grant = self._of(client, key)

        if grant is None or not _same(refresh_token.token, grant.refresh):
            raise TokenError("invalid_grant", "refresh token does not exist")

        return self._issue(key, grant)

    async def load_access_token(self, token: str) -> AccessToken | None:
        key = _key(ACCESS, token)
        grant = self._live(key)
        expires = grant.access.get(_digest(token), 0) if grant else 0

        if grant is None or expires <= time.time():
            return None

        return AccessToken(
            token=token,
            client_id=grant.client_id,
            scopes=[SCOPE],
            expires_at=int(expires),
            resource=self._resource,
            subject=key,
        )

    async def verify_token(self, token: str) -> AccessToken | None:
        return await self.load_access_token(token)

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        await self._revoke(cast(str, token.subject), "the application asked for it")

    def _issue(self, key: str, grant: Grant) -> OAuthToken:
        now = time.time()
        access, digest = _create(ACCESS, key)
        refresh, grant.refresh = _create(REFRESH, key)
        expires = min(now + ACCESS_SECS, grant.expires)
        valid = [(held, until) for held, until in grant.access.items() if until > now]

        grant.access = dict([*valid[-MAX_ACCESS + 1 :], (digest, expires)])

        return OAuthToken(
            access_token=access,
            token_type="Bearer",  # noqa: S106
            expires_in=int(expires - now),
            refresh_token=refresh,
            scope=SCOPE,
        )

    def _live(self, key: str) -> Grant | None:
        grant = self._grants.get(key)

        if grant and grant.deadline <= time.time():
            self.forget(key)

            return None

        return grant

    def _of(self, client: OAuthClientInformationFull, key: str) -> Grant | None:
        grant = self._live(key)

        return grant if grant and grant.client_id == client.client_id else None

    async def _revoke(self, key: str, reason: str) -> None:
        grant = self._grants.pop(key, None)

        if grant:
            logger.warning("a grant was revoked: %s", reason)

            await self._end(grant.session)


def _create(prefix: str, key: str) -> tuple[str, str]:
    token = f"{prefix}{key}_{secrets.token_urlsafe(32)}"

    return token, _digest(token)


def _key(prefix: str, token: str) -> str:
    return token.removeprefix(prefix).partition("_")[0] if token.startswith(prefix) else ""


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "surrogatepass")).hexdigest()


def _same(token: str, digest: str) -> bool:
    return hmac.compare_digest(_digest(token), digest)
