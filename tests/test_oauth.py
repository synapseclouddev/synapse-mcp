import base64
import hashlib
import json
import logging
import os
import re
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from html import unescape
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from starlette.testclient import TestClient

from synapse_mcp.config import CLIENTS, OAuthConfig, read_oauth_config
from synapse_mcp.errors import ConfigError
from synapse_mcp.oauth.app import create_app
from synapse_mcp.oauth.clients import Clients, allows_redirect, read_document, safe_redirect
from synapse_mcp.oauth.limits import Attempts, network
from synapse_mcp.oauth.state import State
from tests.fake import KEY

ISSUER = "https://mcp.example.com"
RESOURCE = f"{ISSUER}/mcp"
CLAUDE, CLAUDE_CODE = CLIENTS
CALLBACK = "https://claude.ai/api/mcp/auth_callback"
VERIFIER = "v" * 50
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
DASHBOARD = "https://app.example.com"
ADMIN = "syn_admin_"
LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
ACCEPT = {"Accept": "application/json, text/event-stream"}

DOCUMENTS = {
    CLAUDE: {
        "client_id": CLAUDE,
        "client_name": "Claude",
        "redirect_uris": [CALLBACK],
        "token_endpoint_auth_method": "none",
    },
    CLAUDE_CODE: {
        "client_id": CLAUDE_CODE,
        "client_name": "Claude Code",
        "redirect_uris": ["http://localhost/callback", "http://127.0.0.1/callback"],
        "token_endpoint_auth_method": "none",
    },
}

ASK = {
    "client_id": CLAUDE,
    "redirect_uri": CALLBACK,
    "response_type": "code",
    "code_challenge": CHALLENGE,
    "code_challenge_method": "S256",
    "state": "st&<te",
    "scope": "synapse",
    "resource": RESOURCE,
}


class Synapse:
    """A server with one cluster for each email. The machine of each one is named after its owner."""

    def __init__(self) -> None:
        self.sessions: dict[str, str] = {}
        self.ended: list[str] = []
        self.offers: dict[str, tuple[str, str]] = {}
        self.calls: list[httpx2.Request] = []
        self.count = 0
        self.failure = 0

    def share(self, email: str, secret_sha256: str) -> str:
        code = f"offer-{len(self.calls)}-{len(self.offers)}-{email}"
        self.offers[code] = (email, secret_sha256)

        return code

    def answer(self, request: httpx2.Request) -> httpx2.Response:
        self.calls.append(request)

        if self.failure:
            return httpx2.Response(self.failure, text="broken")

        body = json.loads(request.content or "null")

        if request.url.path == "/v1/sessions/share":
            owner = request.headers["authorization"].removeprefix(f"Bearer {ADMIN}")

            if "@" not in owner:
                return httpx2.Response(401, text=f"no cluster with {owner}")

            return httpx2.Response(200, json={"code": self.share(owner, body["secret_sha256"])})

        if request.url.path == "/v1/sessions/claim":
            email, digest = self.offers.pop(body["code"], ("", ""))

            if digest != hashlib.sha256(body["secret"].encode()).hexdigest():
                return httpx2.Response(401, text=f"wrong {body['secret']}")

            self.count += 1
            session = f"syn_session_app_{self.count:064}"
            self.sessions[session] = email

            return httpx2.Response(200, json={"token": session, "expires_secs": 604800})

        session = request.headers.get("authorization", "").removeprefix("Bearer ")

        if session not in self.sessions:
            return httpx2.Response(401, text="the session ended")

        if request.url.path == "/v1/sessions/end":
            self.ended.append(session)
            del self.sessions[session]

            return httpx2.Response(200)

        if request.url.path == "/v1/cluster" and session.startswith("syn_key_"):
            return httpx2.Response(200, json={"id": "abc", "application": {"name": "ci", "rules": {}}})

        if request.url.path == "/v1/cluster":
            return httpx2.Response(409, text=f"no {session}")

        return httpx2.Response(200, json=[{"name": self.sessions[session], "state": "online"}])


class Service:
    def __init__(self, client: TestClient, synapse: Synapse) -> None:
        self.http = client
        self.synapse = synapse

    def allow(self, email: str = "ana@example.com", **changes: str) -> httpx2.Response:
        """Agrees as a person does: in the dashboard, or with the token of the cluster where there is none."""
        page = self.http.get("/authorize", params={**ASK, **changes})

        if page.status_code == 200:
            return self.enter(ADMIN + email, **changes)

        if not page.headers.get("location", "").startswith(DASHBOARD):
            return page

        request = answer(page)["request"]
        secret = self.http.get(f"/connect/{request}").json()["secret_sha256"]

        return self.back(request, self.synapse.share(email, secret))

    def enter(
        self, token: str, origin: str = ISSUER, action: str = "allow", **changes: str
    ) -> httpx2.Response:
        form = {**ASK, "token": token, "action": action, **changes}

        return self.http.post("/authorize", data=form, headers={"Origin": origin})

    def start(self, **headers: str) -> str:
        return answer(self.http.get("/authorize", params=ASK, headers=headers))["request"]

    def back(self, request: str, code: str = "") -> httpx2.Response:
        return self.http.get("/connected", params={"request": request, "code": code})

    def code(self, email: str = "ana@example.com", **changes: str) -> str:
        return answer(self.allow(email, **changes))["code"]

    def exchange(self, code: str, /, **changes: str) -> httpx2.Response:
        form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": CALLBACK,
            "client_id": CLAUDE,
            "code_verifier": VERIFIER,
            "resource": RESOURCE,
        }

        return self.http.post("/token", data={**form, **changes})

    def refresh(self, token: str, client_id: str = CLAUDE) -> httpx2.Response:
        form = {"grant_type": "refresh_token", "refresh_token": token, "client_id": client_id}

        return self.http.post("/token", data=form)

    def tokens(self, email: str = "ana@example.com") -> dict[str, Any]:
        response = self.exchange(self.code(email))

        assert response.status_code == 200, response.text

        return dict(response.json())

    def rpc(self, token: str | None, body: dict[str, Any] = LIST, **headers: str) -> httpx2.Response:
        bearer = {"Authorization": f"Bearer {token}"} if token else {}

        return self.http.post("/mcp", json=body, headers={**ACCEPT, **bearer, **headers})

    def call(self, token: str, tool: str) -> dict[str, Any]:
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": {}}}

        return dict(self.rpc(token, body).json()["result"])

    def result(self, token: str, tool: str) -> dict[str, Any]:
        return dict(json.loads(self.call(token, tool)["content"][0]["text"]))

    def machine(self, token: str) -> str:
        return str(self.result(token, "nodes_list")["nodes"][0]["name"])


def answer(response: httpx2.Response) -> dict[str, str]:
    assert response.status_code == 303, response.text

    return {
        name: values[0] for name, values in parse_qs(urlsplit(response.headers["location"]).query).items()
    }


def documents(request: httpx2.Request) -> httpx2.Response:
    return httpx2.Response(200, json=DOCUMENTS[str(request.url)])


def wait(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    clock = time.time() + seconds
    monkeypatch.setattr("time.time", lambda: clock)


@contextmanager
def running(
    dashboard: str,
    synapse: Synapse,
    state: Path | None = None,
    documents: Callable[[httpx2.Request], httpx2.Response] = documents,
) -> Iterator[Service]:
    app = create_app(
        OAuthConfig("https://synapse.test", ISSUER, dashboard, state=state),
        httpx2.MockTransport(synapse.answer),
        httpx2.MockTransport(documents),
    )

    with TestClient(app, base_url=ISSUER, follow_redirects=False, client=("10.0.0.2", 1)) as client:
        yield Service(client, synapse)


def serve(dashboard: str) -> Iterator[Service]:
    with running(dashboard, Synapse()) as service:
        yield service


@pytest.fixture(params=[DASHBOARD, ""], ids=["dashboard", "token"])
def service(request: pytest.FixtureRequest) -> Iterator[Service]:
    yield from serve(request.param)


@pytest.fixture
def cloud() -> Iterator[Service]:
    yield from serve(DASHBOARD)


@pytest.fixture
def alone() -> Iterator[Service]:
    """A server without a dashboard."""
    yield from serve("")


def test_a_person_connects_and_reaches_the_cluster(service: Service) -> None:
    back = service.allow()

    assert back.headers["location"].startswith(f"{CALLBACK}?")
    assert (answer(back)["state"], answer(back)["iss"]) == (ASK["state"], ISSUER)

    response = service.exchange(answer(back)["code"])
    tokens = response.json()

    assert response.headers["cache-control"] == "no-store"
    assert (tokens["token_type"], tokens["expires_in"], tokens["scope"]) == ("Bearer", 900, "synapse")
    assert service.machine(tokens["access_token"]) == "ana@example.com"
    assert "syn_session_" not in response.text + back.headers["location"]


def test_the_metadata_leads_from_the_refusal_to_the_endpoints(service: Service) -> None:
    refusal = service.rpc(None)
    address = re.search(r'resource_metadata="([^"]+)"', refusal.headers["www-authenticate"])

    assert refusal.status_code == 401
    assert 'scope="synapse"' in refusal.headers["www-authenticate"]
    assert address

    resource = service.http.get(address[1]).json()

    assert (resource["resource"], resource["authorization_servers"]) == (RESOURCE, [ISSUER])

    server = service.http.get("/.well-known/oauth-authorization-server").json()

    assert server["issuer"] == ISSUER
    assert server["code_challenge_methods_supported"] == ["S256"]
    assert server["token_endpoint_auth_methods_supported"] == ["none"]
    assert server["client_id_metadata_document_supported"] is True
    assert server["authorization_response_iss_parameter_supported"] is True
    assert "registration_endpoint" not in server
    assert service.http.post("/register", json={}).status_code == 404


@pytest.mark.parametrize("method", ["GET", "POST", "DELETE"])
def test_every_method_needs_a_token(service: Service, method: str) -> None:
    assert service.http.request(method, "/mcp", headers=ACCEPT).status_code == 401


@pytest.mark.parametrize("kind", ["refresh_token", "session", "changed", "empty", "query"])
def test_refuses_what_is_not_an_access_token(service: Service, kind: str) -> None:
    tokens = service.tokens()
    session = next(iter(service.synapse.sessions))
    values = {
        "refresh_token": tokens["refresh_token"],
        "session": session,
        "changed": tokens["access_token"][:-1] + "~",
        "empty": "syn_mcp_access__",
        "query": "",
    }

    response = service.rpc(values[kind])

    assert response.status_code == 401
    assert session not in response.text
    assert service.http.post(f"/mcp?access_token={tokens['access_token']}", json=LIST).status_code == 401


def test_each_person_reaches_only_their_cluster_at_the_same_time(service: Service) -> None:
    people = [f"person{number}@example.com" for number in range(6)]
    tokens = {email: service.tokens(email)["access_token"] for email in people}
    turns = people * 10

    with ThreadPoolExecutor(8) as pool:
        machines = list(pool.map(lambda email: service.machine(tokens[email]), turns))

    assert machines == turns


def test_the_token_page_names_who_asks_and_cannot_be_framed(alone: Service) -> None:
    response = alone.http.get("/authorize", params=ASK)
    policy = response.headers["content-security-policy"]
    text = unescape(response.text)

    assert response.status_code == 200
    assert "Connect Claude to your Synapse cluster" in text
    assert "<strong>claude.ai</strong>" in text
    assert "without a\nsandbox" in text
    assert "synapsecloud.dev" not in text
    assert "frame-ancestors 'none'" in policy
    assert "form-action 'self' https://claude.ai;" in policy
    assert "st&<te" not in response.text
    assert response.headers["cache-control"] == "no-store"


def test_the_dashboard_signs_people_in(cloud: Service) -> None:
    left = cloud.http.get("/authorize", params=ASK)
    request = answer(left)["request"]
    cookie = left.headers["set-cookie"]
    details = cloud.http.get(f"/connect/{request}")

    assert left.headers["location"] == f"{DASHBOARD}/dashboard/connect?request={request}"
    assert cookie.startswith(f"__Host-synapse-{request}=")
    assert all(part in cookie for part in ("HttpOnly", "Secure", "SameSite=lax", "Path=/"))
    assert details.json().keys() == {"application", "returns_to", "secret_sha256"}
    assert (details.json()["application"], details.json()["returns_to"]) == ("Claude", "claude.ai")
    assert "access-control-allow-origin" not in details.headers
    assert not cloud.synapse.calls


def test_no_password_or_token_is_asked_where_there_is_a_dashboard(cloud: Service) -> None:
    assert cloud.enter(f"{ADMIN}ana@example.com").status_code == 405
    assert not cloud.synapse.calls


def test_only_the_browser_that_left_can_come_back(cloud: Service) -> None:
    request = cloud.start()
    secret = cloud.http.get(f"/connect/{request}").json()["secret_sha256"]
    code = cloud.synapse.share("ana@example.com", secret)
    cookies = dict(cloud.http.cookies)

    cloud.http.cookies.clear()

    assert cloud.back(request, code).status_code == 400

    cloud.http.cookies.set(f"__Host-synapse-{request}", "guess")

    assert cloud.back(request, code).status_code == 400
    assert not cloud.synapse.calls

    cloud.http.cookies.clear()
    cloud.http.cookies.update(cookies)

    assert "code" in answer(cloud.back(request, code))


def test_a_request_is_answered_once(cloud: Service) -> None:
    request = cloud.start()

    assert answer(cloud.back(request))["error"] == "access_denied"
    assert cloud.back(request).status_code == 400
    assert cloud.http.get(f"/connect/{request}").status_code == 404
    assert not cloud.synapse.calls


def test_a_code_of_another_request_is_refused(cloud: Service) -> None:
    first, second = cloud.start(), cloud.start()
    secret = cloud.http.get(f"/connect/{first}").json()["secret_sha256"]
    code = cloud.synapse.share("eva@example.com", secret)

    assert answer(cloud.back(second, code))["error"] == "access_denied"
    assert not cloud.synapse.sessions


def test_a_request_is_forgotten(cloud: Service, monkeypatch: pytest.MonkeyPatch) -> None:
    request, clock = cloud.start(), time.time()
    monkeypatch.setattr("time.time", lambda: clock + 901)

    assert cloud.http.get(f"/connect/{request}").status_code == 404
    assert cloud.back(request, "code").status_code == 400


def test_limits_the_requests_of_an_address(cloud: Service) -> None:
    def start(address: str) -> int:
        return cloud.http.get(
            "/authorize", params=ASK, headers={"X-Forwarded-For": f"1.1.1.1, {address}"}
        ).status_code

    assert [start("8.8.8.8") for _ in range(61)] == [303] * 60 + [429]
    assert start("8.8.4.4") == 303


@pytest.mark.parametrize(
    "changes",
    [
        {"client_id": "https://evil.example/client.json"},
        {"client_id": "https://claude.ai/oauth/other"},
        {"client_id": ""},
        {"redirect_uri": "https://evil.example/callback"},
        {"redirect_uri": f"{CALLBACK}/more"},
        {"redirect_uri": f"{CALLBACK}?next=x"},
        {"redirect_uri": "https://claude.ai.evil.example/api/mcp/auth_callback"},
        {"redirect_uri": "https://claude.ai@evil.example/api/mcp/auth_callback"},
        {"redirect_uri": "http://claude.ai/api/mcp/auth_callback"},
        {"redirect_uri": "http://localhost:3000/callback"},
        {"redirect_uri": "javascript:alert(1)"},
        {"redirect_uri": ""},
    ],
)
def test_never_redirects_to_an_unknown_address(service: Service, changes: dict[str, str]) -> None:
    for response in (service.http.get("/authorize", params={**ASK, **changes}), service.allow(**changes)):
        assert response.status_code == 400
        assert "location" not in response.headers

    assert not service.synapse.calls


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"response_type": "token"}, "unsupported_response_type"),
        ({"code_challenge": ""}, "invalid_request"),
        ({"code_challenge": "short"}, "invalid_request"),
        ({"code_challenge_method": "plain"}, "invalid_request"),
        ({"code_challenge_method": ""}, "invalid_request"),
        ({"scope": "synapse admin"}, "invalid_scope"),
        ({"resource": ""}, "invalid_target"),
        ({"resource": "https://other.example/mcp"}, "invalid_target"),
    ],
)
def test_refuses_a_weak_request_before_asking_for_a_password(
    service: Service, changes: dict[str, str], error: str
) -> None:
    for response in (service.http.get("/authorize", params={**ASK, **changes}), service.allow(**changes)):
        assert answer(response)["error"] == error
        assert answer(response)["iss"] == ISSUER

    assert not service.synapse.calls


def test_refuses_a_repeated_parameter(service: Service) -> None:
    pairs = {**ASK, "redirect_uri": [CALLBACK, "https://evil.example"]}

    assert service.http.get("/authorize", params=pairs).status_code == 400


def test_a_native_application_picks_its_port(service: Service) -> None:
    changes = {"client_id": CLAUDE_CODE, "redirect_uri": "http://localhost:3118/callback"}
    code = service.code(**changes)

    assert service.exchange(code, **changes).status_code == 200


def test_the_token_page_warns_about_programs_of_this_computer(alone: Service) -> None:
    changes = {"client_id": CLAUDE_CODE, "redirect_uri": "http://localhost:3118/callback"}

    assert "a program on this computer" in alone.http.get("/authorize", params={**ASK, **changes}).text


@pytest.mark.parametrize("origin", ["https://evil.example", "null", ""])
def test_only_its_own_page_can_send_the_form(alone: Service, origin: str) -> None:
    assert alone.enter(f"{ADMIN}ana@example.com", origin).status_code == 403
    assert not alone.synapse.calls


def test_a_person_can_say_no(alone: Service) -> None:
    assert answer(alone.enter("", action="cancel"))["error"] == "access_denied"
    assert not alone.synapse.calls


def test_the_token_of_the_cluster_is_used_once_and_not_kept(alone: Service) -> None:
    alone.machine(alone.tokens()["access_token"])
    paths = [
        request.url.path
        for request in alone.synapse.calls
        if request.headers.get("authorization") == f"Bearer {ADMIN}ana@example.com"
    ]

    assert paths == ["/v1/sessions/share"]


@pytest.mark.parametrize("token", ["", "syn_join_" + "a" * 64, "with space", "caf\u00e9"])
def test_refuses_what_cannot_be_the_token_of_a_cluster(alone: Service, token: str) -> None:
    assert alone.enter(token).status_code == 400
    assert not alone.synapse.calls


def test_a_wrong_token_says_nothing_more(alone: Service, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    response = alone.enter("syn_admin_wrong")

    assert response.status_code == 401
    assert "no cluster with this token" in response.text
    assert "syn_admin_wrong" not in response.text + caplog.text


@pytest.mark.parametrize(("status", "text"), [(404, "0.12.0"), (409, "no owner"), (500, "Try again later")])
def test_says_why_a_server_cannot_open_a_session(alone: Service, status: int, text: str) -> None:
    alone.synapse.failure = status

    response = alone.enter(f"{ADMIN}ana@example.com")

    assert response.status_code >= 400
    assert text in response.text


def test_the_logs_have_no_secret(
    service: Service, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level(logging.DEBUG)
    code = service.code()
    tokens = service.exchange(code).json()
    service.machine(tokens["access_token"])
    service.refresh(tokens["refresh_token"])
    wait(monkeypatch, 31)
    service.refresh(tokens["refresh_token"])

    assert "a refresh token was used twice" in caplog.text

    for secret in (ADMIN, "ana@example.com", code, *tokens.values(), "syn_session_"):
        if isinstance(secret, str) and secret not in ("Bearer", "synapse"):
            assert secret not in caplog.text


def test_limits_the_attempts_of_an_address(alone: Service) -> None:
    def attempt(forwarded: str) -> int:
        return alone.http.post(
            "/authorize",
            data={**ASK, "token": "syn_admin_wrong", "action": "allow"},
            headers={"Origin": ISSUER, "X-Forwarded-For": forwarded},
        ).status_code

    assert [attempt(f"9.9.9.{number}, 8.8.8.8") for number in range(21)] == [401] * 20 + [429]
    assert attempt("8.8.4.4") == 401
    assert len(alone.synapse.calls) == 21


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"code_verifier": "w" * 50}, "invalid_grant"),
        ({"redirect_uri": "https://claude.ai/other"}, "invalid_request"),
        ({"client_id": CLAUDE_CODE}, "invalid_grant"),
        ({"client_id": "https://evil.example/client.json"}, "invalid_client"),
        ({"code": "syn_mcp_code_x_y"}, "invalid_grant"),
        ({"grant_type": "client_credentials"}, "unsupported_grant_type"),
        ({"grant_type": "password"}, "unsupported_grant_type"),
    ],
)
def test_a_code_needs_all_that_was_asked_with_it(
    service: Service, changes: dict[str, str], error: str
) -> None:
    response = service.exchange(service.code(), **changes)

    assert response.status_code in (400, 401)
    assert response.json()["error"] == error


def test_a_code_without_a_verifier_is_worth_nothing(service: Service) -> None:
    form = {"grant_type": "authorization_code", "code": service.code(), "client_id": CLAUDE}

    assert service.http.post("/token", data={**form, "redirect_uri": CALLBACK}).status_code == 400


def test_a_code_works_once_and_its_reuse_ends_the_access(service: Service) -> None:
    code = service.code()
    tokens = service.exchange(code).json()

    assert service.exchange(code).json()["error"] == "invalid_grant"
    assert service.rpc(tokens["access_token"]).status_code == 401
    assert len(service.synapse.ended) == 1


def test_refresh_tokens_rotate_and_a_reuse_ends_the_access(
    service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = service.tokens()
    second = service.refresh(first["refresh_token"]).json()

    assert second["refresh_token"] != first["refresh_token"]
    assert service.machine(second["access_token"]) == "ana@example.com"

    wait(monkeypatch, 31)

    assert service.refresh(first["refresh_token"]).json()["error"] == "invalid_grant"
    assert service.rpc(second["access_token"]).status_code == 401
    assert service.refresh(second["refresh_token"]).json()["error"] == "invalid_grant"
    assert len(service.synapse.ended) == 1


def test_processes_that_refresh_together_stay_connected(service: Service) -> None:
    first = service.tokens()["refresh_token"]

    with ThreadPoolExecutor(4) as pool:
        answers = [response.json() for response in pool.map(service.refresh, [first] * 4)]

    assert len({tokens["refresh_token"] for tokens in answers}) == 1
    assert len({tokens["access_token"] for tokens in answers}) == 4
    assert all(service.machine(tokens["access_token"]) == "ana@example.com" for tokens in answers)
    assert service.refresh(answers[0]["refresh_token"]).status_code == 200


def test_a_repeated_refresh_is_not_answered_once_its_successor_was_used(service: Service) -> None:
    first = service.tokens()
    second = service.refresh(first["refresh_token"]).json()
    third = service.refresh(second["refresh_token"]).json()

    assert service.refresh(first["refresh_token"]).json()["error"] == "invalid_grant"
    assert service.rpc(third["access_token"]).status_code == 401
    assert len(service.synapse.ended) == 1


def test_a_restart_signs_nobody_out(tmp_path: Path) -> None:
    synapse = Synapse()

    with running(DASHBOARD, synapse, tmp_path) as before:
        tokens = before.tokens()

    with running(DASHBOARD, synapse, tmp_path) as after:
        assert after.rpc(tokens["access_token"]).status_code == 401

        fresh = after.refresh(tokens["refresh_token"]).json()

        assert after.machine(fresh["access_token"]) == "ana@example.com"

    with running(DASHBOARD, synapse, tmp_path) as again:
        assert again.refresh(fresh["refresh_token"]).status_code == 200


def test_a_sign_in_made_before_tokens_told_their_end_survives_an_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def old(prefix: str, key: str, _: float) -> tuple[str, str]:
        token = f"{prefix}{key}_{'x' * 43}"

        return token, hashlib.sha256(token.encode()).hexdigest()

    synapse = Synapse()

    with monkeypatch.context() as patch, running(DASHBOARD, synapse, tmp_path) as before:
        patch.setattr("synapse_mcp.oauth.grants._create", old)
        tokens = before.tokens()

    with running(DASHBOARD, synapse, tmp_path) as after:
        fresh = after.refresh(tokens["refresh_token"]).json()

        assert after.machine(fresh["access_token"]) == "ana@example.com"


def test_a_long_session_renews_its_access_over_restarts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    synapse = Synapse()
    clock = time.time()

    with running(DASHBOARD, synapse, tmp_path) as service:
        tokens = service.tokens()

    for hours in range(12, 7 * 24, 12):
        monkeypatch.setattr("time.time", lambda now=clock + hours * 3600: now)

        with running(DASHBOARD, synapse, tmp_path) as service:
            tokens = service.refresh(tokens["refresh_token"]).json()

            assert service.machine(tokens["access_token"]) == "ana@example.com"


def test_without_a_folder_a_restart_ends_the_access() -> None:
    synapse = Synapse()

    with running(DASHBOARD, synapse) as before:
        tokens = before.tokens()

    with running(DASHBOARD, synapse) as after:
        assert after.refresh(tokens["refresh_token"]).json()["error"] == "invalid_grant"


def test_a_restart_keeps_expiry_reuse_and_client_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    synapse = Synapse()

    with running(DASHBOARD, synapse, tmp_path) as before:
        used = before.tokens()
        current = before.refresh(used["refresh_token"]).json()
        other = before.tokens("eva@example.com")

    with running(DASHBOARD, synapse, tmp_path) as after:
        assert after.refresh(other["refresh_token"], CLAUDE_CODE).json()["error"] == "invalid_grant"
        assert after.refresh(used["refresh_token"]).json()["error"] == "invalid_grant"
        assert after.refresh(current["refresh_token"]).json()["error"] == "invalid_grant"
        assert after.refresh(other["refresh_token"]).status_code == 200

    wait(monkeypatch, 7 * 24 * 3600 + 5)

    with running(DASHBOARD, synapse, tmp_path):
        assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("restart", [False, True])
def test_a_revoked_grant_leaves_the_disk(tmp_path: Path, restart: bool) -> None:
    synapse = Synapse()

    with running(DASHBOARD, synapse, tmp_path) as service:
        tokens = service.tokens()

        if not restart:
            service.http.post("/revoke", data={"token": tokens["refresh_token"], "client_id": CLAUDE})

    with running(DASHBOARD, synapse, tmp_path) as service:
        if restart:
            service.http.post("/revoke", data={"token": tokens["refresh_token"], "client_id": CLAUDE})

        assert len(synapse.ended) == 1
        assert not list(tmp_path.iterdir())
        assert service.refresh(tokens["refresh_token"]).json()["error"] == "invalid_grant"


def test_the_disk_has_no_token_and_no_session(tmp_path: Path) -> None:
    synapse = Synapse()

    with running(DASHBOARD, synapse, tmp_path) as service:
        code = service.code()
        tokens = service.exchange(code).json()

    [path] = tmp_path.iterdir()
    text = path.read_text()

    for secret in (code, tokens["access_token"], tokens["refresh_token"], *synapse.sessions):
        assert secret not in text

    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0


def test_a_changed_file_opens_nothing(tmp_path: Path) -> None:
    synapse = Synapse()

    with running(DASHBOARD, synapse, tmp_path) as before:
        tokens = before.tokens()

    [path] = tmp_path.iterdir()
    path.write_text(json.dumps({**json.loads(path.read_text()), "expires": time.time() * 2}))

    with running(DASHBOARD, synapse, tmp_path) as after:
        assert after.refresh(tokens["refresh_token"]).json()["error"] == "invalid_grant"
        assert not list(tmp_path.iterdir())


def test_a_grant_that_cannot_be_saved_leaves_no_replaced_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(path: Path, text: str) -> None:
        raise OSError

    with running(DASHBOARD, Synapse(), tmp_path) as service:
        tokens = service.tokens()
        monkeypatch.setattr("synapse_mcp.oauth.state._write", full)
        fresh = service.refresh(tokens["refresh_token"]).json()

        assert not list(tmp_path.iterdir())
        assert service.machine(fresh["access_token"]) == "ana@example.com"


def test_does_not_start_with_a_folder_it_cannot_write(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_text("")

    with pytest.raises(ConfigError, match="SYNAPSE_MCP_STATE"):
        State(path)


def test_a_refusal_says_when_the_access_ended(service: Service, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = 1_800_000_000
    monkeypatch.setattr("time.time", lambda: clock)
    tokens = service.tokens()

    monkeypatch.setattr("time.time", lambda: clock + 901)
    response = service.rpc(tokens["access_token"])
    reason = response.json()["error_description"]

    assert response.status_code == 401
    assert reason.startswith("the access expired at 2027-01-15 08:15 UTC: refresh it")
    assert f'error_description="{reason}"' in response.headers["www-authenticate"]
    assert "resource_metadata=" in response.headers["www-authenticate"]

    fresh = service.refresh(tokens["refresh_token"]).json()
    service.http.post("/revoke", data={"token": fresh["refresh_token"], "client_id": CLAUDE})

    def refused() -> str:
        return str(service.refresh(fresh["refresh_token"]).json()["error_description"])

    assert refused().startswith("the sign-in ended before 2027-01-22 08:00 UTC, when it would expire")

    monkeypatch.setattr("time.time", lambda: clock + 7 * 24 * 3600)

    assert refused().startswith("the sign-in expired at 2027-01-22 08:00 UTC: connect Synapse again")


@pytest.mark.parametrize("token", ["syn_mcp_refresh_x", 'syn_mcp_refresh_"', "x"])
def test_a_refusal_repeats_nothing_of_an_unknown_token(service: Service, token: str) -> None:
    answer = service.refresh(token).json()

    assert answer["error"] == "invalid_grant"
    assert answer["error_description"].endswith("connect Synapse again in the settings of the assistant")
    assert token not in answer["error_description"].split()


def test_a_client_document_that_fails_does_not_refuse_the_client() -> None:
    def failing(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(500)

    with running(DASHBOARD, Synapse(), documents=failing) as service:
        response = service.refresh("syn_mcp_refresh_x")

        assert (response.status_code, response.headers["retry-after"]) == (503, "10")
        assert service.refresh("syn_mcp_refresh_x", "https://evil.example").status_code == 401


def test_a_refresh_token_belongs_to_its_client(service: Service) -> None:
    tokens = service.tokens()

    assert service.refresh(tokens["refresh_token"], CLAUDE_CODE).json()["error"] == "invalid_grant"
    assert service.rpc(tokens["access_token"]).status_code == 200


def test_tokens_expire(service: Service, monkeypatch: pytest.MonkeyPatch) -> None:
    code, tokens = service.code(), service.tokens()
    clock = time.time()

    def later(seconds: float) -> None:
        monkeypatch.setattr("time.time", lambda: clock + seconds)

    later(61)

    assert service.exchange(code).json()["error"] == "invalid_grant"

    later(901)

    assert service.rpc(tokens["access_token"]).status_code == 401

    fresh = service.refresh(tokens["refresh_token"]).json()

    assert service.rpc(fresh["access_token"]).status_code == 200

    later(7 * 24 * 3600 + 5)

    assert service.refresh(fresh["refresh_token"]).json()["error"] == "invalid_grant"


@pytest.mark.parametrize("kind", ["access_token", "refresh_token"])
def test_revocation_ends_the_session(service: Service, kind: str) -> None:
    tokens = service.tokens()

    def revoke(client_id: str) -> int:
        return service.http.post("/revoke", data={"token": tokens[kind], "client_id": client_id}).status_code

    assert revoke(CLAUDE_CODE) == 200
    assert not service.synapse.ended

    assert revoke(CLAUDE) == 200
    assert len(service.synapse.ended) == 1
    assert service.rpc(tokens["access_token"]).status_code == 401
    assert service.refresh(tokens["refresh_token"]).json()["error"] == "invalid_grant"


def test_the_key_of_an_application_is_its_own_session(alone: Service) -> None:
    alone.synapse.sessions[KEY] = "ci"
    back = alone.enter(KEY)
    tokens = alone.exchange(answer(back)["code"]).json()

    assert KEY not in back.headers["location"] + json.dumps(tokens)
    assert alone.machine(tokens["access_token"]) == "ci"
    assert alone.result(tokens["access_token"], "cluster_get")["application"]["name"] == "ci"

    form = {"token": tokens["refresh_token"], "client_id": CLAUDE}

    assert alone.http.post("/revoke", data=form).status_code == 200
    assert not alone.synapse.ended
    assert alone.rpc(tokens["access_token"]).status_code == 401
    assert alone.enter(KEY.replace("d", "e")).status_code == 401


def test_a_session_ended_on_the_server_ends_the_access(service: Service) -> None:
    tokens = service.tokens()
    service.synapse.sessions.clear()

    result = service.call(tokens["access_token"], "nodes_list")

    assert result["isError"] is True
    assert "connect Synapse again" in result["content"][0]["text"]
    assert re.search(r"this one until \d{4}-\d\d-\d\d \d\d:\d\d UTC", result["content"][0]["text"])
    assert service.rpc(tokens["access_token"]).status_code == 401


def test_an_error_never_shows_the_session(service: Service) -> None:
    result = service.call(service.tokens()["access_token"], "cluster_get")

    assert result["isError"] is True
    assert "syn_session_" not in json.dumps(result)


def test_the_hosted_server_has_no_files(service: Service) -> None:
    tools = service.rpc(service.tokens()["access_token"]).json()["result"]["tools"]

    assert len(tools) == 24
    assert "tasks_save" not in {tool["name"] for tool in tools}
    assert all(tool["title"] and "readOnlyHint" in tool["annotations"] for tool in tools)


def test_refuses_other_hosts_and_origins(service: Service) -> None:
    token = service.tokens()["access_token"]

    assert service.rpc(token, Host="evil.example").status_code == 421
    assert service.rpc(token, Origin="https://evil.example").status_code == 403
    assert service.rpc(token, Origin="https://claude.ai").status_code == 200


@pytest.mark.parametrize(
    "changes",
    [
        {"client_id": f"{CLAUDE}/"},
        {"token_endpoint_auth_method": "client_secret_basic"},
        {"redirect_uris": []},
        {"redirect_uris": "https://claude.ai"},
        {"redirect_uris": [CALLBACK, "http://evil.example"]},
        {"redirect_uris": ["custom:/callback"]},
    ],
)
def test_refuses_a_bad_client_document(changes: dict[str, Any]) -> None:
    assert read_document(CLAUDE, {**DOCUMENTS[CLAUDE], **changes}) is None


@pytest.mark.anyio
async def test_a_client_document_is_kept_when_its_host_fails() -> None:
    clock, asked, status = [0.0], [0], [200]

    def answered(request: httpx2.Request) -> httpx2.Response:
        asked[0] += 1

        return httpx2.Response(status[0], json=DOCUMENTS[str(request.url)])

    clients = Clients([CLAUDE], httpx2.MockTransport(answered), lambda: clock[0])

    assert await clients.get(CLAUDE_CODE) is None
    assert await clients.get(CLAUDE) and await clients.get(CLAUDE)
    assert asked == [1]

    clock[0], status[0] = 301, 302

    assert await clients.get(CLAUDE) and await clients.get(CLAUDE)
    assert asked == [2]

    clock[0] = 25 * 3600

    assert await clients.get(CLAUDE) is None


def test_redirects_match_exactly() -> None:
    native = read_document(CLAUDE_CODE, DOCUMENTS[CLAUDE_CODE])

    assert native
    assert allows_redirect(native, "http://127.0.0.1:9/callback")
    assert not allows_redirect(native, "http://127.0.0.1:9/callback?x=1")
    assert not allows_redirect(native, "http://localhost:9/other")
    assert not allows_redirect(native, "http://localhost:9@evil.example/callback")
    assert not safe_redirect("https://claude.ai/#x")
    assert not safe_redirect("https://[bad")


def test_attempts_come_back_and_an_ipv6_network_is_one() -> None:
    clock = [0.0]
    attempts = Attempts(2, 60, lambda: clock[0])

    assert [attempts.take("a") for _ in range(3)] == [True, True, False]

    clock[0] = 60

    assert attempts.take("a")
    assert network("2600:1:2:3::1") == network("2600:1:2:3:ffff::2")
    assert network("2600:1:2:3::1") != network("2600:1:2:4::1")
    assert network("::ffff:8.8.8.8") == network("8.8.8.8")


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"SYNAPSE_MCP_PUBLIC_URL": "http://mcp.example.com"},
        {"SYNAPSE_MCP_PUBLIC_URL": f"{ISSUER}/path"},
        {"SYNAPSE_MCP_PUBLIC_URL": ISSUER, "SYNAPSE_URL": "http://server.example.com"},
        {"SYNAPSE_MCP_PUBLIC_URL": ISSUER, "SYNAPSE_URL": "http://8.8.8.8:7878"},
        {"SYNAPSE_MCP_PUBLIC_URL": ISSUER, "SYNAPSE_MCP_DASHBOARD": "http://app.example.com"},
        {"SYNAPSE_MCP_PUBLIC_URL": ISSUER, "SYNAPSE_TOKEN": "syn_admin_x"},
        {"SYNAPSE_MCP_PUBLIC_URL": ISSUER, "SYNAPSE_MCP_TOKEN": "x" * 40},
        {"SYNAPSE_MCP_PUBLIC_URL": ISSUER, "SYNAPSE_MCP_FILES": "files"},
        {"SYNAPSE_MCP_PUBLIC_URL": ISSUER, "SYNAPSE_MCP_SHOW_JOIN_TOKEN": "1"},
    ],
)
def test_does_not_start_unsafe(env: dict[str, str]) -> None:
    with pytest.raises(ConfigError):
        read_oauth_config(env)


def test_reads_the_public_address() -> None:
    config = read_oauth_config({"SYNAPSE_MCP_PUBLIC_URL": f"{ISSUER}/"}, "127.0.0.1")

    assert (config.issuer, config.resource, config.clients) == (ISSUER, RESOURCE, CLIENTS)
    assert config.state is None


def test_reads_the_folder_of_the_grants() -> None:
    config = read_oauth_config({"SYNAPSE_MCP_PUBLIC_URL": ISSUER, "SYNAPSE_MCP_STATE": "/data"})

    assert config.state == Path("/data")


@pytest.mark.parametrize(
    ("env", "url", "dashboard"),
    [
        ({}, "https://server.synapsecloud.dev", "https://app.synapsecloud.dev"),
        ({"SYNAPSE_URL": "https://synapse.example.com"}, "https://synapse.example.com", ""),
        (
            {"SYNAPSE_URL": "https://synapse.example.com", "SYNAPSE_MCP_DASHBOARD": f"{DASHBOARD}/"},
            "https://synapse.example.com",
            DASHBOARD,
        ),
        ({"SYNAPSE_URL": "http://synapse:7878"}, "http://synapse:7878", ""),
        ({"SYNAPSE_URL": "http://192.168.0.10:7878"}, "http://192.168.0.10:7878", ""),
    ],
)
def test_the_cloud_is_only_a_default(env: dict[str, str], url: str, dashboard: str) -> None:
    config = read_oauth_config({"SYNAPSE_MCP_PUBLIC_URL": ISSUER, **env})

    assert (config.url, config.dashboard) == (url, dashboard)
