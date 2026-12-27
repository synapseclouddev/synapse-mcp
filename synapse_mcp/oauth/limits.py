import time
from collections.abc import Callable
from ipaddress import IPv6Address, IPv6Network, ip_address

from starlette.requests import HTTPConnection

KEYS = 20_000


class Attempts:
    """Counts the attempts of each key in a window that starts with the first one."""

    def __init__(self, limit: int, window: float, now: Callable[[], float] = time.monotonic) -> None:
        self._limit = limit
        self._window = window
        self._now = now
        self._held: dict[str, tuple[float, int]] = {}

    def take(self, key: str) -> bool:
        now = self._now()
        since, count = self._held.get(key, (now, 0))

        if now - since >= self._window:
            since, count = now, 0

        if key not in self._held and len(self._held) >= KEYS:
            self._forget(now)

        self._held[key] = (since, count + 1)

        return count < self._limit

    def clear(self, key: str) -> None:
        self._held.pop(key, None)

    def _forget(self, now: float) -> None:
        self._held = {key: held for key, held in self._held.items() if now - held[0] < self._window}

        while len(self._held) >= KEYS:
            del self._held[next(iter(self._held))]


def visitor(connection: HTTPConnection) -> str:
    """The public address of a person, or nothing when it cannot be told.

    The forwarded header counts only from a private address, where a proxy runs, and only its last entry.
    """
    peer = connection.client.host if connection.client else ""
    forwarded = connection.headers.getlist("x-forwarded-for")

    if forwarded and not _public(peer):
        peer = forwarded[-1].rpartition(",")[2].strip()

    return peer if _public(peer) else ""


def network(address: str) -> str:
    """One IPv6 customer gets at least a /64, so it counts as one address."""
    if not address:
        return "unknown"

    parsed = ip_address(address)

    if isinstance(parsed, IPv6Address) and not parsed.ipv4_mapped:
        return str(IPv6Network((parsed, 64), strict=False))

    return str(getattr(parsed, "ipv4_mapped", None) or parsed)


def _public(address: str) -> bool:
    try:
        parsed = ip_address(address)

    except ValueError:
        return False

    return (getattr(parsed, "ipv4_mapped", None) or parsed).is_global
