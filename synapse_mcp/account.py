import argparse
import getpass
import os
import sys
from collections.abc import Awaitable, Callable, Mapping
from typing import TypeVar

import anyio
import httpx2

from synapse_mcp.client import Client
from synapse_mcp.config import (
    DEFAULT_URL,
    check_token,
    is_loopback,
    parse_url,
    read_login,
    refuse_join,
)
from synapse_mcp.errors import ConfigError, SynapseError
from synapse_mcp.store import Credentials, Store

SESSION_PREFIX = "syn_session_"
COMMANDS = ("login", "logout", "password", "join-token")
MIN_PASSWORD = 12
MAX_PASSWORD = 256

T = TypeVar("T")


def run(arguments: list[str], env: Mapping[str, str] = os.environ) -> None:
    parser = argparse.ArgumentParser(prog="synapse-mcp")
    commands = parser.add_subparsers(dest="command", required=True)

    login_parser = commands.add_parser("login", help="sign in and store the token on this machine")
    login_parser.add_argument("url", nargs="?", help=f"server, {DEFAULT_URL} by default")
    login_parser.add_argument("--token", action="store_true", help="paste a token in place of signing in")
    commands.add_parser("logout", help="end the session and delete the stored token")
    commands.add_parser("join-token", help="show the secret that adds machines to the cluster")

    password_parser = commands.add_parser("password", help="change or recover the password of the owner")
    actions = password_parser.add_subparsers(dest="action", required=True)
    actions.add_parser("change", help="change it, signed in")

    for name, text in (("forgot", "email a link to choose a new one"), ("reset", "use that link")):
        actions.add_parser(name, help=text).add_argument("url", nargs="?", help="server of the cluster")

    options = parser.parse_args(arguments)

    try:
        if options.command == "logout":
            logout(Store(env))

        elif options.command == "join-token":
            join_token(env, Store(env))

        elif options.command == "password" and options.action == "change":
            change_password(env, Store(env))

        elif options.command == "password":
            url = _server(options.url, env, Store(env))
            recover = forgot_password if options.action == "forgot" else reset_password
            recover(url)

        else:
            url = parse_url(options.url or env.get("SYNAPSE_URL") or DEFAULT_URL)
            login(url, Store(env), paste=options.token)

    except SynapseError as error:
        print(f"synapse-mcp: {error}", file=sys.stderr)
        sys.exit(2)

    except (KeyboardInterrupt, EOFError):
        sys.exit(130)


def login(url: str, store: Store, *, paste: bool, transport: httpx2.AsyncBaseTransport | None = None) -> None:
    _terminal("login")
    _announce(url)

    if paste:
        token = refuse_join(check_token(getpass.getpass("Token: ").strip(), "the token"))
        _call(Client(url, token, transport), Client.info)

    else:
        print("Email: ", end="", file=sys.stderr, flush=True)
        email = input().strip()
        password = getpass.getpass("Password: ")
        client = Client(url, None, transport, secrets=(password,))
        token = check_token(_call(client, lambda it: it.sign_in(email, password)), "the token")

    place = store.save(Credentials(url=url, token=token))
    print(f"Logged in. The token is in {place}.", file=sys.stderr)

    if token.startswith(SESSION_PREFIX):
        print("The session lasts 7 days.", file=sys.stderr)


def logout(store: Store, transport: httpx2.AsyncBaseTransport | None = None) -> None:
    stored = store.load()

    if stored is None:
        print("Not logged in.", file=sys.stderr)

        return

    store.delete()

    if stored.token.startswith(SESSION_PREFIX):
        try:
            _call(Client(stored.url, stored.token, transport), Client.sign_out)

        except SynapseError as error:
            print(f"Token deleted here, but the session was not ended: {error}", file=sys.stderr)

            return

        print("Logged out: the session ended.", file=sys.stderr)

    else:
        print("Token deleted here. An admin token stays valid on the server.", file=sys.stderr)


def change_password(
    env: Mapping[str, str], store: Store, transport: httpx2.AsyncBaseTransport | None = None
) -> None:
    _terminal("password change")
    credentials = read_login(env, store.load)
    _announce(credentials.url)

    current = getpass.getpass("Current password: ")
    password = _new_password()
    client = Client(credentials.url, credentials.token, transport, secrets=(current, password))
    _call(client, lambda it: it.change_password(current, password))

    print("The password was changed and every session ended.", file=sys.stderr)
    stored = store.load()

    if stored and stored.token == credentials.token and stored.token.startswith(SESSION_PREFIX):
        store.delete()
        print("Sign in again with `synapsecloud-mcp login` and restart the assistant.", file=sys.stderr)


def forgot_password(url: str, transport: httpx2.AsyncBaseTransport | None = None) -> None:
    _terminal("password forgot")
    _announce(url)

    print("Email: ", end="", file=sys.stderr, flush=True)
    email = input().strip()
    _call(Client(url, None, transport), lambda it: it.forgot_password(email))

    print(
        "If this email owns a cluster, a link is on its way. It works once and for 30 minutes.\n"
        "Then run `synapsecloud-mcp password reset`.",
        file=sys.stderr,
    )


def reset_password(url: str, transport: httpx2.AsyncBaseTransport | None = None) -> None:
    _terminal("password reset")
    _announce(url)

    recovery = getpass.getpass("Link of the email, or its token: ").strip().rpartition("#")[2]

    if not recovery:
        raise ConfigError("the link has no token")

    password = _new_password()
    client = Client(url, None, transport, secrets=(recovery, password))
    _call(client, lambda it: it.reset_password(recovery, password))

    print("The password was changed and every session ended. Sign in again.", file=sys.stderr)


def join_token(
    env: Mapping[str, str], store: Store, transport: httpx2.AsyncBaseTransport | None = None
) -> None:
    _terminal("join-token")

    if not sys.stdout.isatty():
        raise ConfigError("join-token shows a secret: do not send it to a file or a pipe")

    credentials = read_login(env, store.load)
    _announce(credentials.url)
    info = _call(Client(credentials.url, credentials.token, transport), Client.info)
    token = info.get("join_token")

    if not token:
        raise SynapseError(f"{credentials.url} did not give a join token")

    print(
        "Whoever has this token can add a machine that receives your work. Keep it secret.", file=sys.stderr
    )
    print(token)


def _terminal(command: str) -> None:
    if not sys.stdin.isatty():
        raise ConfigError(f"{command} handles secrets: run it in a terminal")


def _announce(url: str) -> None:
    if url.startswith("http://") and not is_loopback(httpx2.URL(url).host):
        print("Warning: this address has no TLS, so the network can read what you send.", file=sys.stderr)

    print(f"Server: {url}", file=sys.stderr)


def _server(url: str | None, env: Mapping[str, str], store: Store) -> str:
    stored = store.load()

    return parse_url(url or env.get("SYNAPSE_URL") or (stored.url if stored else DEFAULT_URL))


def _new_password() -> str:
    password = getpass.getpass(f"New password, {MIN_PASSWORD} characters or more: ")

    if len(password) < MIN_PASSWORD or len(password.encode()) > MAX_PASSWORD:
        raise ConfigError(f"the password needs {MIN_PASSWORD} to {MAX_PASSWORD} characters")

    if getpass.getpass("New password again: ") != password:
        raise ConfigError("the passwords are not the same")

    return password


def _call(client: Client, action: Callable[[Client], Awaitable[T]]) -> T:
    async def send() -> T:
        try:
            return await action(client)

        finally:
            await client.aclose()

    return anyio.run(send)
