import json
import os
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

import keyring

SERVICE = "synapse-mcp"
ACCOUNT = "default"


@dataclass(frozen=True)
class Credentials:
    """A token and the only address it may be sent to."""

    url: str
    token: str = field(repr=False)


class Store:
    """Keeps one login in the keychain of the system, or in a private file without one."""

    def __init__(self, env: Mapping[str, str]) -> None:
        base = env.get("XDG_CONFIG_HOME") or Path(env.get("HOME") or Path.home()) / ".config"
        self.path = Path(base) / SERVICE / "credentials.json"

    def load(self) -> Credentials | None:
        text = self._read_file() or self._read_keychain()

        if not text:
            return None

        try:
            content = json.loads(text)

            return Credentials(url=str(content["url"]), token=str(content["token"]))

        except (ValueError, KeyError, TypeError):
            return None

    def save(self, credentials: Credentials) -> str:
        """Returns where the login was stored."""
        text = json.dumps({"url": credentials.url, "token": credentials.token})

        try:
            keyring.set_password(SERVICE, ACCOUNT, text)

        except Exception:
            self._write_file(text)
            self._delete_keychain()

            return str(self.path)

        self.path.unlink(missing_ok=True)

        return "the keychain of the system"

    def delete(self) -> None:
        self.path.unlink(missing_ok=True)
        self._delete_keychain()

    def _read_file(self) -> str | None:
        try:
            return self.path.read_text()

        except FileNotFoundError:
            return None

    def _write_file(self, text: str) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path.unlink(missing_ok=True)

        descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)

        with os.fdopen(descriptor, "w") as file:
            file.write(text)

    def _read_keychain(self) -> str | None:
        try:
            return keyring.get_password(SERVICE, ACCOUNT)

        except Exception:
            return None

    def _delete_keychain(self) -> None:
        with suppress(Exception):
            keyring.delete_password(SERVICE, ACCOUNT)
