import hashlib
import hmac
import json
import logging
import os
import re
import secrets
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from synapse_mcp.errors import ConfigError

KEY = re.compile(r"[0-9a-f]{32}")
NONCE = 12

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Saved:
    """A grant on disk: digests, and a session that only the current refresh token opens."""

    client_id: str
    expires: float
    code: str = field(repr=False)
    refresh: str = field(repr=False)
    session: str = field(repr=False)


class State:
    """Keeps each grant in a private file of a folder. Without a folder it keeps nothing."""

    def __init__(self, folder: Path | None = None) -> None:
        self._folder = folder

        if folder is None:
            return

        probe = folder / f".{secrets.token_hex(8)}"

        try:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            _write(probe, "")
            probe.unlink()

        except OSError as error:
            raise ConfigError(f"cannot write in SYNAPSE_MCP_STATE: {type(error).__name__}") from None

    def save(self, key: str, saved: Saved) -> None:
        """A grant that cannot be saved leaves no older version behind, whose token was already replaced."""
        path = self._path(key)

        if path is None:
            return

        draft = path.with_suffix(".tmp")

        try:
            draft.unlink(missing_ok=True)
            _write(draft, json.dumps(asdict(saved)))
            draft.replace(path)

        except OSError as error:
            logger.error("a grant was not saved: %s", type(error).__name__)

            with suppress(OSError):
                draft.unlink(missing_ok=True)

            self.delete(key)

    def load(self, key: str) -> Saved | None:
        path = self._path(key)

        if path is None:
            return None

        try:
            content = json.loads(path.read_text())

            return Saved(
                client_id=str(content["client_id"]),
                expires=float(content["expires"]),
                code=str(content["code"]),
                refresh=str(content["refresh"]),
                session=str(content["session"]),
            )

        except FileNotFoundError:
            return None

        except (OSError, ValueError, KeyError, TypeError) as error:
            logger.error("a saved grant cannot be read: %s", type(error).__name__)

            return None

    def delete(self, key: str) -> None:
        path = self._path(key)

        if path is None:
            return

        try:
            path.unlink(missing_ok=True)

        except OSError as error:
            logger.error("a saved grant was not deleted: %s", type(error).__name__)

    def keys(self) -> set[str]:
        if self._folder is None:
            return set()

        return {path.stem for path in self._folder.glob("*.json") if KEY.fullmatch(path.stem)}

    def purge(self, now: float) -> None:
        for key in self.keys():
            saved = self.load(key)

            if saved and saved.expires <= now:
                self.delete(key)

    def _path(self, key: str) -> Path | None:
        return self._folder / f"{key}.json" if self._folder and KEY.fullmatch(key) else None


def seal(text: str, token: str, bound: str) -> str:
    """Encrypts a text with a token of 256 random bits, for whoever shows the token and the same `bound`."""
    nonce = secrets.token_bytes(NONCE)

    return (nonce + AESGCM(_secret(token)).encrypt(nonce, text.encode(), bound.encode())).hex()


def unseal(sealed: str, token: str, bound: str) -> str | None:
    try:
        content = bytes.fromhex(sealed)

        return AESGCM(_secret(token)).decrypt(content[:NONCE], content[NONCE:], bound.encode()).decode()

    except (InvalidTag, ValueError):
        return None


def _secret(token: str) -> bytes:
    return hmac.digest(token.encode(), b"synapse-mcp sealed session", hashlib.sha256)


def _write(path: Path, text: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)

    with os.fdopen(descriptor, "w") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())
