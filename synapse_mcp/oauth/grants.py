import hashlib
import hmac
import json
import logging
import re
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
from synapse_mcp.oauth.state import Saved, State, seal, unseal

CODE_SECS = 60
ACCESS_SECS = 15 * 60
REPEAT_SECS = 30
SWEEP_SECS = 3600
SESSION_SECS = 7 * 24 * 3600
MAX_GRANTS = 10_000
MAX_ACCESS = 20

CODE = "syn_mcp_code_"
ACCESS = "syn_mcp_access_"
REFRESH = "syn_mcp_refresh_"  # noqa: S105
ENDS = re.compile(r"[0-9a-f]{32}_([0-9]{10})_[A-Za-z0-9_-]{43}")
AGAIN = "connect Synapse again in the settings of the assistant"

logger = logging.getLogger(__name__)


@dataclass(eq=False)
class Grant:
    """What one person allowed one application, with the Synapse session it acts with.

    After a restart the session is `sealed` until the refresh token is shown.
    """

    client_id: str
    session: str = field(repr=False)
    code: str = field(repr=False)
    expires: float
    code_expires: float = 0
    challenge: str = field(default="", repr=False)
    redirect_uri: str = ""
    refresh: str = field(default="", repr=False)
    sealed: str = field(default="", repr=False)
    replaced: str = field(default="", repr=False)
    replaced_until: float = 0
    successor: str = field(default="", repr=False)
    access: dict[str, float] = field(default_factory=dict, repr=False)

    @property
    def deadline(self) -> float:
        return self.expires if self.refresh else self.code_expires


class Grants(OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]):
    """Issues and checks tokens. It holds digests of tokens, never the tokens.

    It lives in memory, and `state` keeps what a refresh needs after a restart.
    `end` closes the Synapse session of a grant that was revoked.
    """

    def __init__(
        self,
        clients: Clients,
        resource: str,
        end: Callable[[str], Awaitable[None]],
        state: State | None = None,
    ) -> None:
        self._clients = clients
        self._resource = resource
        self._end = end
        self._state = state or State()
        self._grants: dict[str, Grant] = {}
        self._swept = 0.0

        self._sweep(time.time())

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        raise NotImplementedError

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        raise NotImplementedError

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        return await self._clients.get(client_id)

    def full(self) -> bool:
        if self._count() >= MAX_GRANTS:
            self._sweep(time.time())

        return self._count() >= MAX_GRANTS

    def _count(self) -> int:
        return len(self._state.keys() | self._grants.keys())

    def _sweep(self, now: float) -> None:
        self._grants = {key: grant for key, grant in self._grants.items() if grant.deadline > now}
        self._state.purge(now)
        self._swept = now

    def open(self, client_id: str, session: str, challenge: str, redirect_uri: str) -> str:
        """Returns the authorization code of a new grant."""
        key = secrets.token_hex(16)
        now = time.time()
        code, digest = _create(CODE, key, now + CODE_SECS)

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

    def signed_out(self, key: str | None) -> str:
        """Says why a call has no session anymore."""
        grant = self._live(key or "")
        until = f", this one until {_date(grant.expires)}," if grant else ""

        return (
            f"the session ended: a sign-in lasts 7 days{until} and ends sooner "
            f"when it is disconnected or the password changes. To go on, {AGAIN}"
        )

    def forget(self, key: str) -> None:
        self._grants.pop(key, None)
        self._state.delete(key)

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

        if not _same(refresh_token, grant.refresh) and not _repeated(refresh_token, grant):
            await self._revoke(key, "a refresh token was used twice")

            return None

        if not grant.session:
            session = unseal(grant.sealed, refresh_token, _bound(key, grant))

            if session is None:
                await self._revoke(key, "its saved session cannot be opened")

                return None

            grant.session = session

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

        if grant and _repeated(refresh_token.token, grant):
            successor = unseal(grant.successor, refresh_token.token, _bound(key, grant))

            if successor:
                return self._answer(key, grant, successor)

        if grant is None or not _same(refresh_token.token, grant.refresh):
            raise TokenError("invalid_grant", "refresh token does not exist")

        return self._issue(key, grant, refresh_token.token)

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

    def _issue(self, key: str, grant: Grant, used: str = "") -> OAuthToken:
        refresh, digest = _create(REFRESH, key, grant.expires)
        bound = _bound(key, grant)

        if used:
            grant.replaced, grant.replaced_until = grant.refresh, time.time() + REPEAT_SECS
            grant.successor = seal(refresh, used, bound)

        grant.refresh = digest

        self._state.save(
            key,
            Saved(
                client_id=grant.client_id,
                expires=grant.expires,
                code=grant.code,
                refresh=digest,
                session=seal(grant.session, refresh, bound),
            ),
        )

        return self._answer(key, grant, refresh)

    def _answer(self, key: str, grant: Grant, refresh: str) -> OAuthToken:
        now = time.time()
        expires = min(now + ACCESS_SECS, grant.expires)
        access, digest = _create(ACCESS, key, expires)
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
        now = time.time()

        if now - self._swept >= SWEEP_SECS:
            self._sweep(now)

        grant = self._grants.get(key) or self._restore(key)

        if grant and grant.deadline <= now:
            self.forget(key)

            return None

        return grant

    def _restore(self, key: str) -> Grant | None:
        saved = self._state.load(key)

        if saved is None:
            return None

        self._grants[key] = Grant(
            client_id=saved.client_id,
            session="",
            code=saved.code,
            expires=saved.expires,
            refresh=saved.refresh,
            sealed=saved.session,
        )

        return self._grants[key]

    def _of(self, client: OAuthClientInformationFull, key: str) -> Grant | None:
        grant = self._live(key)

        return grant if grant and grant.client_id == client.client_id else None

    async def _revoke(self, key: str, reason: str) -> None:
        grant = self._grants.get(key)
        self.forget(key)

        if grant:
            logger.warning("a grant was revoked: %s", reason)

        if grant and grant.session:
            await self._end(grant.session)


def refusal(token: str) -> str:
    """Says when a refused token ended. The token tells it, so that this works without its grant."""
    kind = REFRESH if token.startswith(REFRESH) else ACCESS
    name, remedy = ("sign-in", AGAIN) if kind == REFRESH else ("access", f"refresh it, or {AGAIN}")
    ends = ENDS.fullmatch(token.removeprefix(kind))

    if ends is None:
        return f"the {name} is not valid: {remedy}"

    if int(ends[1]) <= time.time():
        return f"the {name} expired at {_date(int(ends[1]))}: {remedy}"

    return f"the {name} ended before {_date(int(ends[1]))}, when it would expire: {remedy}"


def _date(moment: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(moment))


def _create(prefix: str, key: str, expires: float) -> tuple[str, str]:
    token = f"{prefix}{key}_{int(expires)}_{secrets.token_urlsafe(32)}"

    return token, _digest(token)


def _key(prefix: str, token: str) -> str:
    return token.removeprefix(prefix).partition("_")[0] if token.startswith(prefix) else ""


def _bound(key: str, grant: Grant) -> str:
    return json.dumps([key, grant.client_id, grant.expires])


def _repeated(token: str, grant: Grant) -> bool:
    """Whether the token was replaced moments ago: the answer was lost, or two processes share it."""
    return grant.replaced_until > time.time() and _same(token, grant.replaced)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "surrogatepass")).hexdigest()


def _same(token: str, digest: str) -> bool:
    return hmac.compare_digest(_digest(token), digest)
