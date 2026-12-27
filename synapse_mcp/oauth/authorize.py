import hashlib
import hmac
import logging
import re
import secrets
import time
from dataclasses import dataclass, field
from urllib.parse import urlencode, urlsplit

import httpx2
from mcp.server.auth.provider import construct_redirect_uri
from starlette.datastructures import FormData, QueryParams
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response

from synapse_mcp.account import SESSION_PREFIX
from synapse_mcp.client import Client
from synapse_mcp.config import KEY_PREFIX, OAuthConfig, check_token, refuse_join
from synapse_mcp.errors import ConfigError, ServerError, SynapseError
from synapse_mcp.oauth import page
from synapse_mcp.oauth.clients import SCOPE, allows_redirect
from synapse_mcp.oauth.grants import Grants
from synapse_mcp.oauth.limits import Attempts, network, visitor

FIELDS = (
    "client_id",
    "redirect_uri",
    "response_type",
    "code_challenge",
    "code_challenge_method",
    "state",
    "scope",
    "resource",
)
CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")
WINDOW = 15 * 60
ADDRESS_TOKENS = 20
ADDRESS_STARTS = 60
PENDING_SECS = 15 * 60
MAX_PENDING = 10_000
NO_STORE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
TOO_MANY = "Too many attempts. Wait 15 minutes and try again."
BUSY = "The server is busy. Try again later."
UNAVAILABLE = "Synapse cannot sign you in now. Try again later."
TOO_OLD = "This Synapse server cannot connect applications. Update it to 0.12.0 or newer."
NO_OWNER = "This cluster has no owner. Give it one with `synapse token --email` and try again."

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Asked:
    """An authorization request whose client and redirect address were checked."""

    application: str
    fields: dict[str, str]

    @property
    def redirect_uri(self) -> str:
        return self.fields["redirect_uri"]


@dataclass(frozen=True)
class Pending:
    """A request that waits for the person to come back from the dashboard."""

    asked: Asked
    secret: str = field(repr=False)
    browser: str = field(repr=False)
    expires: float


class Refused(Exception):
    def __init__(self, response: Response) -> None:
        self.response = response


class Authorize:
    """The authorization endpoint. It checks the request and learns whose cluster it is for.

    With a dashboard, the person signs in and agrees there. Without one, a page here asks for the token of
    the cluster. Either way the Synapse server opens a session for this grant, and nothing else is kept.
    """

    def __init__(
        self, grants: Grants, config: OAuthConfig, transport: httpx2.AsyncBaseTransport | None = None
    ) -> None:
        self._grants = grants
        self._config = config
        self._transport = transport
        self._tokens = Attempts(ADDRESS_TOKENS, WINDOW)
        self._starts = Attempts(ADDRESS_STARTS, WINDOW)
        self._pending: dict[str, Pending] = {}

    async def handle(self, request: Request) -> Response:
        try:
            if request.method == "POST":
                return await self._read_token(request)

            asked = await self._read(request.query_params)

            if self._config.dashboard:
                return self._leave(request, asked)

            return page.sign_in(asked.application, asked.redirect_uri, asked.fields)

        except Refused as refused:
            return refused.response

    async def describe(self, request: Request) -> Response:
        """Tells the dashboard who asks, so that it does not have to believe an address."""
        pending = self._waiting(request.path_params["request"])

        if pending is None:
            return JSONResponse({"error": "not_found"}, 404, NO_STORE)

        answer = {
            "application": pending.asked.application,
            "returns_to": urlsplit(pending.asked.redirect_uri).hostname,
            "secret_sha256": _digest(pending.secret),
        }

        return JSONResponse(answer, headers=NO_STORE)

    async def finish(self, request: Request) -> Response:
        """The person comes back from the dashboard, in the browser that left."""
        key = request.query_params.get("request", "")
        pending = self._waiting(key)
        browser = request.cookies.get(self._cookie(key), "")

        if pending is None or not hmac.compare_digest(_digest(browser), pending.browser):
            return page.refusal("This request was used, is too old or was started in another browser.")

        del self._pending[key]

        response = await self._connect(pending, request.query_params.get("code", ""))
        response.delete_cookie(self._cookie(key), secure=self._secure, httponly=True, samesite="lax")

        return response

    async def _connect(self, pending: Pending, code: str) -> Response:
        fields = pending.asked.fields

        if not code:
            return self._back(fields, error="access_denied")

        try:
            session = await self._claim(code, pending.secret)

        except ServerError as error:
            logger.warning("the server refused to open a session: %s", error.status)

            return self._back(fields, error="access_denied" if error.status == 401 else "server_error")

        except SynapseError:
            return self._back(fields, error="temporarily_unavailable")

        return self._grant(pending.asked, session)

    def _leave(self, request: Request, asked: Asked) -> Response:
        address = visitor(request)

        if address and not self._starts.take(network(address)):
            raise Refused(page.refusal(TOO_MANY, 429))

        if len(self._pending) >= MAX_PENDING:
            now = time.time()
            self._pending = {key: held for key, held in self._pending.items() if held.expires > now}

        if len(self._pending) >= MAX_PENDING or self._grants.full():
            raise Refused(page.refusal(BUSY, 503))

        key, browser = secrets.token_hex(16), secrets.token_urlsafe(32)

        self._pending[key] = Pending(
            asked=asked,
            secret=secrets.token_urlsafe(32),
            browser=_digest(browser),
            expires=time.time() + PENDING_SECS,
        )

        target = f"{self._config.dashboard}/dashboard/connect?{urlencode({'request': key})}"
        response = RedirectResponse(target, 303, NO_STORE)
        response.set_cookie(
            self._cookie(key),
            browser,
            max_age=PENDING_SECS,
            secure=self._secure,
            httponly=True,
            samesite="lax",
        )

        return response

    def _waiting(self, key: str) -> Pending | None:
        pending = self._pending.get(key)

        if pending and pending.expires <= time.time():
            del self._pending[key]

            return None

        return pending

    @property
    def _secure(self) -> bool:
        return self._config.issuer.startswith("https://")

    def _cookie(self, key: str) -> str:
        return f"{'__Host-' if self._secure else ''}synapse-{key}"

    async def _read_token(self, request: Request) -> Response:
        if self._config.dashboard:
            raise Refused(page.refusal("Sign in through the dashboard.", 405))

        if request.headers.get("origin") != self._config.issuer:
            raise Refused(page.refusal("The form was not sent by this page.", 403))

        form = await request.form()
        asked = await self._read(form)

        if form.get("action") != "allow":
            return self._back(asked.fields, error="access_denied")

        try:
            token = refuse_join(check_token(str(form.get("token") or "").strip(), "the token"))

        except ConfigError:
            return self._again(
                asked,
                "Enter the admin token of the cluster or the key of an application, not the join token.",
                400,
            )

        if not self._tokens.take(network(visitor(request))):
            logger.warning("a sign in was refused: too many attempts")

            return self._again(asked, TOO_MANY, 429)

        if self._grants.full():
            return self._again(asked, BUSY, 503)

        try:
            session = await self._exchange(token)

        except ServerError as error:
            return self._refuse(asked, error)

        except SynapseError:
            return self._again(asked, UNAVAILABLE, 502)

        return self._grant(asked, session)

    async def _exchange(self, token: str) -> str:
        """Opens a session with the token of the cluster, which is not needed after that.

        The key of an application has no sessions: it is used itself, until the owner revokes it.
        """
        secret = secrets.token_urlsafe(32)
        client = Client(self._config.url, token, self._transport)

        try:
            if token.startswith(KEY_PREFIX):
                await client.info()

                return token

            code = await client.share_session(_digest(secret))

        finally:
            await client.aclose()

        return await self._claim(code, secret)

    async def _claim(self, code: str, secret: str) -> str:
        client = Client(self._config.url, None, self._transport, secrets=(code, secret))

        try:
            session = await client.claim_session(code, secret)

        finally:
            await client.aclose()

        if not session.startswith(SESSION_PREFIX):
            raise SynapseError("the server did not open a session")

        return session

    def _grant(self, asked: Asked, session: str) -> Response:
        code = self._grants.open(
            asked.fields["client_id"], session, asked.fields["code_challenge"], asked.redirect_uri
        )

        return self._back(asked.fields, code=code)

    def _refuse(self, asked: Asked, error: ServerError) -> Response:
        answers = {
            401: ("This server has no cluster with this token.", 401),
            403: ("Enter the admin token of the cluster.", 401),
            404: (TOO_OLD, 502),
            409: (NO_OWNER, 409),
            429: (TOO_MANY, 429),
        }
        reason, status = answers.get(error.status or 0, (UNAVAILABLE, 502))

        return self._again(asked, reason, status)

    def _again(self, asked: Asked, reason: str, status: int) -> Response:
        return page.sign_in(asked.application, asked.redirect_uri, asked.fields, reason, status)

    async def _read(self, params: QueryParams | FormData) -> Asked:
        fields: dict[str, str] = {}

        for name in FIELDS:
            values = params.getlist(name)

            if len(values) > 1 or not all(isinstance(value, str) for value in values):
                raise Refused(page.refusal(f"The request repeats {name}."))

            if values and values[0]:
                fields[name] = str(values[0])

        client = await self._grants.get_client(fields.get("client_id", ""))

        if client is None:
            raise Refused(page.refusal("This application is not known here, or its details cannot be read."))

        if not allows_redirect(client, fields.get("redirect_uri", "")):
            raise Refused(page.refusal("The address to return to does not belong to this application."))

        if problem := self._problem(fields):
            raise Refused(self._back(fields, error=problem[0], error_description=problem[1]))

        return Asked(client.client_name or "", fields)

    def _problem(self, fields: dict[str, str]) -> tuple[str, str] | None:
        if fields.get("response_type") != "code":
            return "unsupported_response_type", "response_type must be code"

        if fields.get("code_challenge_method") != "S256":
            return "invalid_request", "code_challenge_method must be S256"

        if not CHALLENGE.fullmatch(fields.get("code_challenge", "")):
            return "invalid_request", "code_challenge must be a SHA-256 in base64url"

        if set(fields.get("scope", SCOPE).split()) - {SCOPE}:
            return "invalid_scope", f"the only scope is {SCOPE}"

        if fields.get("resource", "").removesuffix("/") != self._config.resource:
            return "invalid_target", f"resource must be {self._config.resource}"

        return None

    def _back(self, fields: dict[str, str], **answer: str) -> Response:
        target = construct_redirect_uri(
            fields["redirect_uri"], **answer, state=fields.get("state"), iss=self._config.issuer
        )

        return RedirectResponse(target, 303, NO_STORE)


def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()
