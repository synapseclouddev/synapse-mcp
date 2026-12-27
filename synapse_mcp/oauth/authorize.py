import logging
import re
from dataclasses import dataclass

import httpx2
from mcp.server.auth.provider import construct_redirect_uri
from starlette.datastructures import FormData, QueryParams
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response

from synapse_mcp.account import SESSION_PREFIX
from synapse_mcp.client import Client
from synapse_mcp.errors import ServerError, SynapseError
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
ADDRESS_LOGINS = 20
EMAIL_LOGINS = 10
TOO_MANY = "Too many attempts. Wait 15 minutes and try again."

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Asked:
    """An authorization request whose client and redirect address were checked."""

    application: str
    fields: dict[str, str]

    @property
    def redirect_uri(self) -> str:
        return self.fields["redirect_uri"]


class Refused(Exception):
    def __init__(self, response: Response) -> None:
        self.response = response


class Authorize:
    """The authorization endpoint: checks the request, signs the person in and asks for consent in one page."""

    def __init__(
        self,
        grants: Grants,
        issuer: str,
        resource: str,
        synapse: str,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._grants = grants
        self._issuer = issuer
        self._resource = resource
        self._synapse = synapse
        self._transport = transport
        self._addresses = Attempts(ADDRESS_LOGINS, WINDOW)
        self._emails = Attempts(EMAIL_LOGINS, WINDOW)

    async def handle(self, request: Request) -> Response:
        try:
            if request.method == "POST":
                return await self._answer(request)

            asked = await self._read(request.query_params)

            return page.sign_in(asked.application, asked.redirect_uri, asked.fields)

        except Refused as refused:
            return refused.response

    async def _answer(self, request: Request) -> Response:
        if request.headers.get("origin") != self._issuer:
            raise Refused(page.refusal("The form was not sent by this page.", 403))

        form = await request.form()
        asked = await self._read(form)

        if form.get("action") != "allow":
            return self._back(asked.fields, error="access_denied")

        email = str(form.get("email") or "").strip().lower()
        password = form.get("password")

        if not 0 < len(email) <= 320 or not isinstance(password, str) or not 0 < len(password) <= 1024:
            return self._again(asked, "Enter your email and password.", 400)

        address = visitor(request)

        if not self._addresses.take(network(address)) or not self._emails.take(email):
            logger.warning("a sign in was refused: too many attempts")

            return self._again(asked, TOO_MANY, 429)

        if self._grants.full():
            return self._again(asked, "The server is busy. Try again later.", 503)

        try:
            session = await self._sign_in(email, password, address)

        except ServerError as error:
            return self._refuse(asked, error)

        except SynapseError:
            return self._again(asked, "Synapse cannot sign you in now. Try again later.", 502)

        self._emails.clear(email)

        code = self._grants.open(
            asked.fields["client_id"], session, asked.fields["code_challenge"], asked.redirect_uri
        )

        return self._back(asked.fields, code=code)

    async def _sign_in(self, email: str, password: str, address: str) -> str:
        client = Client(self._synapse, None, self._transport, secrets=(password,))

        try:
            session = await client.sign_in(email, password, visitor=address)

        finally:
            await client.aclose()

        if not session.startswith(SESSION_PREFIX):
            raise SynapseError("the server did not open a session")

        return session

    def _refuse(self, asked: Asked, error: ServerError) -> Response:
        if error.status in (400, 401, 422):
            return self._again(asked, "Wrong email or password.", 401)

        if error.status == 429:
            return self._again(asked, TOO_MANY, 429)

        return self._again(asked, "Synapse cannot sign you in now. Try again later.", 502)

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

        if fields.get("resource", "").removesuffix("/") != self._resource:
            return "invalid_target", f"resource must be {self._resource}"

        return None

    def _back(self, fields: dict[str, str], **answer: str) -> Response:
        target = construct_redirect_uri(
            fields["redirect_uri"], **answer, state=fields.get("state"), iss=self._issuer
        )

        return RedirectResponse(target, 303, {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
