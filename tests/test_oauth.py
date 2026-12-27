import base64
import hashlib
import json
import logging
import re
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from html import unescape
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

ISSUER = "https://mcp.example.com"
RESOURCE = f"{ISSUER}/mcp"
CLAUDE, CLAUDE_CODE = CLIENTS
CALLBACK = "https://claude.ai/api/mcp/auth_callback"
VERIFIER = "v" * 50
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
PASSWORD = "correct horse battery"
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
        self.logins: list[httpx2.Request] = []
        self.count = 0

    def answer(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/v1/sessions":
            self.logins.append(request)
            body = json.loads(request.content)

            if body["password"] != PASSWORD:
                return httpx2.Response(401, text=f"wrong {body['password']}")

            self.count += 1
            session = f"syn_session_{self.count:064}"
            self.sessions[session] = body["email"]

            return httpx2.Response(200, json={"token": session, "expires_secs": 604800})

        session = request.headers.get("authorization", "").removeprefix("Bearer ")

        if session not in self.sessions:
            return httpx2.Response(401, text="the session ended")

        if request.url.path == "/v1/sessions/end":
            self.ended.append(session)
            del self.sessions[session]

            return httpx2.Response(200)

        if request.url.path == "/v1/cluster":
            return httpx2.Response(409, text=f"no {session}")

        return httpx2.Response(200, json=[{"name": self.sessions[session], "state": "online"}])


class Service:
    def __init__(self, client: TestClient, synapse: Synapse) -> None:
        self.http = client
        self.synapse = synapse

    def allow(
        self, email: str = "ana@example.com", password: str = PASSWORD, origin: str = ISSUER, **changes: str
    ) -> httpx2.Response:
        form = {**ASK, "email": email, "password": password, "action": "allow", **changes}

        return self.http.post("/authorize", data=form, headers={"Origin": origin})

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

    def machine(self, token: str) -> str:
        return str(self.call(token, "list_nodes")["structuredContent"]["nodes"][0]["name"])


def answer(response: httpx2.Response) -> dict[str, str]:
    assert response.status_code == 303, response.text

    return {
        name: values[0] for name, values in parse_qs(urlsplit(response.headers["location"]).query).items()
    }


def documents(request: httpx2.Request) -> httpx2.Response:
    return httpx2.Response(200, json=DOCUMENTS[str(request.url)])


@pytest.fixture
def service() -> Iterator[Service]:
    synapse = Synapse()
    app = create_app(
        OAuthConfig("https://synapse.test", ISSUER),
        httpx2.MockTransport(synapse.answer),
        httpx2.MockTransport(documents),
    )

    with TestClient(app, base_url=ISSUER, follow_redirects=False, client=("10.0.0.2", 1)) as client:
        yield Service(client, synapse)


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


def test_the_page_names_who_asks_and_cannot_be_framed(service: Service) -> None:
    response = service.http.get("/authorize", params=ASK)
    policy = response.headers["content-security-policy"]
    text = unescape(response.text)

    assert response.status_code == 200
    assert "Connect Claude to your Synapse cluster" in text
    assert "<strong>claude.ai</strong>" in text
    assert "without a\nsandbox" in text
    assert "frame-ancestors 'none'" in policy
    assert "form-action 'self' https://claude.ai;" in policy
    assert "st&<te" not in response.text
    assert response.headers["cache-control"] == "no-store"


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

    assert not service.synapse.logins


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

    assert not service.synapse.logins


def test_refuses_a_repeated_parameter(service: Service) -> None:
    pairs = {**ASK, "redirect_uri": [CALLBACK, "https://evil.example"]}

    assert service.http.get("/authorize", params=pairs).status_code == 400


def test_a_native_application_picks_its_port(service: Service) -> None:
    changes = {"client_id": CLAUDE_CODE, "redirect_uri": "http://localhost:3118/callback"}
    page = service.http.get("/authorize", params={**ASK, **changes})

    assert "a program on this computer" in page.text

    code = service.code(**changes)

    assert service.exchange(code, **changes).status_code == 200


@pytest.mark.parametrize("origin", ["https://evil.example", "null", ""])
def test_only_its_own_page_can_send_the_form(service: Service, origin: str) -> None:
    assert service.allow(origin=origin).status_code == 403
    assert not service.synapse.logins


def test_a_person_can_say_no(service: Service) -> None:
    assert answer(service.allow(action="cancel"))["error"] == "access_denied"
    assert not service.synapse.logins


def test_a_wrong_password_says_nothing_more(service: Service, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    response = service.allow(password="not the password")

    assert response.status_code == 401
    assert "Wrong email or password." in response.text
    assert "not the password" not in response.text + caplog.text


def test_the_logs_have_no_secret(service: Service, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    code = service.code()
    tokens = service.exchange(code).json()
    service.machine(tokens["access_token"])
    service.refresh(tokens["refresh_token"])
    service.refresh(tokens["refresh_token"])

    assert "a refresh token was used twice" in caplog.text

    for secret in (PASSWORD, "ana@example.com", code, *tokens.values(), "syn_session_"):
        if isinstance(secret, str) and secret not in ("Bearer", "synapse"):
            assert secret not in caplog.text


def test_limits_the_attempts_on_an_email(service: Service) -> None:
    for number in range(10):
        response = service.http.post(
            "/authorize",
            data={**ASK, "email": "ana@example.com", "password": "no", "action": "allow"},
            headers={"Origin": ISSUER, "X-Forwarded-For": f"8.8.{number}.8"},
        )

        assert response.status_code == 401

    assert service.allow("Ana@example.com ").status_code == 429
    assert len(service.synapse.logins) == 10
    assert service.allow("eva@example.com").status_code == 303


def test_limits_the_attempts_of_an_address(service: Service) -> None:
    def attempt(number: int, forwarded: str) -> int:
        return service.http.post(
            "/authorize",
            data={**ASK, "email": f"p{number}@example.com", "password": "no", "action": "allow"},
            headers={"Origin": ISSUER, "X-Forwarded-For": forwarded},
        ).status_code

    assert [attempt(number, f"9.9.9.{number}, 8.8.8.8") for number in range(21)] == [401] * 20 + [429]
    assert attempt(30, "8.8.4.4") == 401
    assert service.synapse.logins[0].headers["x-synapse-visitor"] == "8.8.8.8"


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


def test_refresh_tokens_rotate_and_a_reuse_ends_the_access(service: Service) -> None:
    first = service.tokens()
    second = service.refresh(first["refresh_token"]).json()

    assert second["refresh_token"] != first["refresh_token"]
    assert service.machine(second["access_token"]) == "ana@example.com"

    assert service.refresh(first["refresh_token"]).json()["error"] == "invalid_grant"
    assert service.rpc(second["access_token"]).status_code == 401
    assert service.refresh(second["refresh_token"]).json()["error"] == "invalid_grant"
    assert len(service.synapse.ended) == 1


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


def test_a_session_ended_on_the_server_ends_the_access(service: Service) -> None:
    tokens = service.tokens()
    service.synapse.sessions.clear()

    result = service.call(tokens["access_token"], "list_nodes")

    assert result["isError"] is True
    assert "connect Synapse again" in result["content"][0]["text"]
    assert service.rpc(tokens["access_token"]).status_code == 401


def test_an_error_never_shows_the_session(service: Service) -> None:
    result = service.call(service.tokens()["access_token"], "get_cluster")

    assert result["isError"] is True
    assert "syn_session_" not in json.dumps(result)


def test_the_hosted_server_has_no_files(service: Service) -> None:
    tools = service.rpc(service.tokens()["access_token"]).json()["result"]["tools"]

    assert len(tools) == 17
    assert "save_task_output" not in {tool["name"] for tool in tools}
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
