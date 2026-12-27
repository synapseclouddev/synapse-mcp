import argparse
import getpass
import os
import sys
from collections.abc import Awaitable, Callable, Mapping
from typing import TypeVar

import anyio
import httpx2

from synapse_mcp.client import Client
from synapse_mcp.config import DEFAULT_URL, check_token, is_loopback, parse_url, refuse_join
from synapse_mcp.errors import ConfigError, SynapseError
from synapse_mcp.store import Credentials, Store

SESSION_PREFIX = "syn_session_"

T = TypeVar("T")


def run(arguments: list[str], env: Mapping[str, str] = os.environ) -> None:
    parser = argparse.ArgumentParser(prog="synapse-mcp")
    commands = parser.add_subparsers(dest="command", required=True)

    login_parser = commands.add_parser("login", help="sign in and store the token on this machine")
    login_parser.add_argument("url", nargs="?", help=f"server, {DEFAULT_URL} by default")
    login_parser.add_argument("--token", action="store_true", help="paste a token in place of signing in")
    commands.add_parser("logout", help="end the session and delete the stored token")

    options = parser.parse_args(arguments)

    try:
        if options.command == "logout":
            logout(Store(env))

        else:
            url = parse_url(options.url or env.get("SYNAPSE_URL") or DEFAULT_URL)
            login(url, Store(env), paste=options.token)

    except SynapseError as error:
        print(f"synapse-mcp: {error}", file=sys.stderr)
        sys.exit(2)

    except (KeyboardInterrupt, EOFError):
        sys.exit(130)


def login(url: str, store: Store, *, paste: bool, transport: httpx2.AsyncBaseTransport | None = None) -> None:
    if not sys.stdin.isatty():
        raise ConfigError("login asks for secrets: run it in a terminal")

    if url.startswith("http://") and not is_loopback(httpx2.URL(url).host):
        print("Warning: this address has no TLS, so the network can read what you send.", file=sys.stderr)

    print(f"Server: {url}", file=sys.stderr)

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


def _call(client: Client, action: Callable[[Client], Awaitable[T]]) -> T:
    async def send() -> T:
        try:
            return await action(client)

        finally:
            await client.aclose()

    return anyio.run(send)
