import json
import stat
from pathlib import Path

import httpx2
import pytest

from synapse_mcp import account
from synapse_mcp.config import read_config, read_http_config
from synapse_mcp.errors import ConfigError, ServerError
from synapse_mcp.store import Credentials, Store
from tests.keychain import MemoryKeychain

ADMIN = "syn_admin_" + "a" * 64
SESSION = "syn_session_" + "b" * 64
PASSWORD = "correct horse battery"
LOCAL = "http://127.0.0.1:7878"


@pytest.fixture
def store(tmp_path: Path) -> Store:
    return Store({"HOME": str(tmp_path)})


class Server:
    def __init__(self, status: int = 200, text: str = "") -> None:
        self.status = status
        self.text = text
        self.requests: list[httpx2.Request] = []

    def transport(self) -> httpx2.MockTransport:
        return httpx2.MockTransport(self.answer)

    def answer(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)

        if self.status != 200:
            return httpx2.Response(self.status, text=self.text)

        return httpx2.Response(200, json={"token": SESSION, "expires_secs": 604800})


def terminal(monkeypatch: pytest.MonkeyPatch, secret: str) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda: "owner@example.com")
    monkeypatch.setattr("getpass.getpass", lambda _: secret)


def test_signs_in_and_never_prints_secrets(
    store: Store, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    server = Server()
    terminal(monkeypatch, PASSWORD)

    account.login(LOCAL, store, paste=False, transport=server.transport())

    assert store.load() == Credentials(LOCAL, SESSION)
    assert str(server.requests[0].url) == f"{LOCAL}/v1/sessions"
    assert json.loads(server.requests[0].content) == {"email": "owner@example.com", "password": PASSWORD}

    shown = "".join(capsys.readouterr())

    assert SESSION not in shown
    assert PASSWORD not in shown


def test_stores_a_pasted_token_after_the_server_takes_it(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = Server()
    terminal(monkeypatch, ADMIN)

    account.login(LOCAL, store, paste=True, transport=server.transport())

    assert store.load() == Credentials(LOCAL, ADMIN)
    assert server.requests[0].headers["authorization"] == f"Bearer {ADMIN}"


def test_a_refused_login_stores_nothing(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    terminal(monkeypatch, PASSWORD)
    server = Server(401, f"wrong {PASSWORD}")

    with pytest.raises(ServerError) as error:
        account.login(LOCAL, store, paste=False, transport=server.transport())

    assert PASSWORD not in str(error.value)
    assert store.load() is None


def test_logout_ends_the_session_and_forgets_it(store: Store) -> None:
    server = Server()
    store.save(Credentials(LOCAL, SESSION))

    account.logout(store, transport=server.transport())

    assert store.load() is None
    assert str(server.requests[0].url) == f"{LOCAL}/v1/sessions/end"


def test_keeps_a_private_file_without_a_keychain(store: Store, keychain: MemoryKeychain) -> None:
    keychain.broken = True

    assert store.save(Credentials(LOCAL, ADMIN)) == str(store.path)
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    assert store.load() == Credentials(LOCAL, ADMIN)

    store.delete()

    assert store.load() is None


@pytest.mark.parametrize("env", [{}, {"SYNAPSE_URL": LOCAL + "/"}, {"SYNAPSE_TOKEN": ""}])
def test_a_stored_token_goes_to_its_own_address(env: dict[str, str]) -> None:
    config = read_config(env, lambda: Credentials(LOCAL, ADMIN))

    assert (config.url, config.token) == (LOCAL, ADMIN)


def test_a_stored_token_goes_nowhere_else() -> None:
    env = {"SYNAPSE_URL": "https://server.synapsecloud.dev"}

    with pytest.raises(ConfigError):
        read_config(env, lambda: Credentials(LOCAL, ADMIN))


def test_the_variables_win_over_the_login() -> None:
    env = {"SYNAPSE_TOKEN": SESSION, "SYNAPSE_URL": "https://other.example.com"}
    config = read_config(env, lambda: Credentials(LOCAL, ADMIN))

    assert (config.url, config.token) == ("https://other.example.com", SESSION)


def test_the_http_token_is_not_the_stored_one() -> None:
    with pytest.raises(ConfigError):
        read_http_config({"SYNAPSE_MCP_TOKEN": ADMIN}, cluster_token=ADMIN)


def secrets(monkeypatch: pytest.MonkeyPatch, *values: str) -> None:
    given = iter(values)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda: "owner@example.com")
    monkeypatch.setattr("getpass.getpass", lambda _: next(given))


def test_changes_the_password_and_drops_the_ended_session(
    store: Store, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    server = Server()
    store.save(Credentials(LOCAL, SESSION))
    secrets(monkeypatch, PASSWORD, "another long password", "another long password")

    account.change_password({}, store, transport=server.transport())

    assert str(server.requests[0].url) == f"{LOCAL}/v1/password"
    assert json.loads(server.requests[0].content) == {
        "current": PASSWORD,
        "password": "another long password",
    }
    assert store.load() is None

    shown = "".join(capsys.readouterr())

    assert not any(secret in shown for secret in (PASSWORD, "another long password", SESSION))


def test_an_admin_login_survives_a_password_change(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    store.save(Credentials(LOCAL, ADMIN))
    secrets(monkeypatch, PASSWORD, "another long password", "another long password")

    account.change_password({}, store, transport=Server().transport())

    assert store.load() == Credentials(LOCAL, ADMIN)


@pytest.mark.parametrize("values", [("short", "short"), ("a long password", "another password")])
def test_a_bad_new_password_is_not_sent(
    store: Store, monkeypatch: pytest.MonkeyPatch, values: tuple[str, str]
) -> None:
    server = Server()
    store.save(Credentials(LOCAL, SESSION))
    secrets(monkeypatch, PASSWORD, *values)

    with pytest.raises(ConfigError):
        account.change_password({}, store, transport=server.transport())

    assert server.requests == []


def test_asks_for_a_recovery_link(monkeypatch: pytest.MonkeyPatch) -> None:
    server = Server()
    secrets(monkeypatch)

    account.forgot_password(LOCAL, transport=server.transport())

    assert json.loads(server.requests[0].content) == {"email": "owner@example.com"}
    assert "authorization" not in server.requests[0].headers


def test_resets_with_the_token_of_the_link(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    server = Server()
    secrets(monkeypatch, "https://cloud.example.com/reset#recovery", PASSWORD, PASSWORD)

    account.reset_password(LOCAL, transport=server.transport())

    assert str(server.requests[0].url) == f"{LOCAL}/v1/password/reset"
    assert json.loads(server.requests[0].content) == {"token": "recovery", "password": PASSWORD}
    assert PASSWORD not in "".join(capsys.readouterr())


def test_shows_the_join_token_only_on_a_terminal(
    store: Store, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def answer(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json={"join_token": "syn_join_shown"})

    store.save(Credentials(LOCAL, ADMIN))
    secrets(monkeypatch)

    with pytest.raises(ConfigError):
        account.join_token({}, store, transport=httpx2.MockTransport(answer))

    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    account.join_token({}, store, transport=httpx2.MockTransport(answer))

    assert capsys.readouterr().out == "syn_join_shown\n"


@pytest.mark.parametrize("command", ["password change", "password forgot", "password reset", "join-token"])
def test_secrets_need_a_terminal(
    command: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)

    with pytest.raises(SystemExit) as error:
        account.run(command.split(), {"HOME": str(tmp_path)})

    assert error.value.code == 2
    assert "terminal" in capsys.readouterr().err
