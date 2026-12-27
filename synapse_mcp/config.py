import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from synapse_mcp.errors import ConfigError
from synapse_mcp.store import Credentials

DEFAULT_URL = "https://server.synapsecloud.dev"
DEFAULT_DASHBOARD = "https://app.synapsecloud.dev"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
JOIN_PREFIX = "syn_join_"
KEY_PREFIX = "syn_key_"
MIN_HTTP_TOKEN = 32
CLIENTS = (
    "https://claude.ai/oauth/mcp-oauth-client-metadata",
    "https://claude.ai/oauth/claude-code-client-metadata",
)
PERSONAL = (
    "SYNAPSE_TOKEN",
    "SYNAPSE_MCP_TOKEN",
    "SYNAPSE_MCP_FILES",
    "SYNAPSE_MCP_PROJECTS",
    "SYNAPSE_MCP_SHOW_JOIN_TOKEN",
    "SYNAPSE_MCP_IMAGE",
    "SYNAPSE_MCP_OUTSIDE_CONTAINERS",
)


@dataclass(frozen=True)
class Config:
    url: str
    token: str = field(repr=False)
    files: Path | None = None
    show_join_token: bool = False
    projects: tuple[Path, ...] = ()
    image: str | None = None
    outside_containers: bool = False


@dataclass(frozen=True)
class HttpConfig:
    host: str
    port: int
    token: str = field(repr=False)
    allowed_hosts: tuple[str, ...] = ()


@dataclass(frozen=True)
class OAuthConfig:
    """A server for many people. It holds no token: each person signs in, in the dashboard when there is one."""

    url: str
    issuer: str
    dashboard: str = ""
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    clients: tuple[str, ...] = CLIENTS

    @property
    def resource(self) -> str:
        return f"{self.issuer}/mcp"


def read_config(env: Mapping[str, str], load: Callable[[], Credentials | None] = lambda: None) -> Config:
    login = read_login(env, load)

    return Config(
        url=login.url,
        token=login.token,
        files=_files(env),
        show_join_token=_on(env, "SYNAPSE_MCP_SHOW_JOIN_TOKEN"),
        projects=_projects(env),
        image=env.get("SYNAPSE_MCP_IMAGE", "").strip() or None,
        outside_containers=_on(env, "SYNAPSE_MCP_OUTSIDE_CONTAINERS"),
    )


def read_login(env: Mapping[str, str], load: Callable[[], Credentials | None] = lambda: None) -> Credentials:
    """SYNAPSE_TOKEN wins. A stored token only goes to the address it was stored with."""
    wanted = env.get("SYNAPSE_URL", "").strip()

    if env.get("SYNAPSE_TOKEN", "").strip():
        token = _secret(env, "SYNAPSE_TOKEN")
        url = parse_url(wanted or DEFAULT_URL)

    else:
        stored = load()

        if stored is None:
            raise ConfigError("SYNAPSE_TOKEN is not set and there is no login: run `synapse-mcp login`")

        token = check_token(stored.token, "the stored token")
        url = parse_url(stored.url)

        if wanted and _origin(parse_url(wanted)) != _origin(url):
            raise ConfigError(
                "SYNAPSE_URL is not the address of the stored login: "
                "run `synapse-mcp login` with it, or set SYNAPSE_TOKEN"
            )

    return Credentials(url=url, token=refuse_join(token))


def refuse_join(token: str) -> str:
    if token.startswith(JOIN_PREFIX):
        raise ConfigError(
            "this is a join token: use the admin token of the cluster or the key of an application"
        )

    return token


def read_http_config(
    env: Mapping[str, str], host: str | None = None, port: int | None = None, cluster_token: str = ""
) -> HttpConfig:
    token = _secret(env, "SYNAPSE_MCP_TOKEN")

    if len(token) < MIN_HTTP_TOKEN:
        raise ConfigError(f"SYNAPSE_MCP_TOKEN needs {MIN_HTTP_TOKEN} characters or more")

    if token in (env.get("SYNAPSE_TOKEN", "").strip(), cluster_token):
        raise ConfigError("SYNAPSE_MCP_TOKEN must not be the token of the cluster")

    host = host or env.get("SYNAPSE_MCP_HOST") or DEFAULT_HOST
    allowed = _list(env, "SYNAPSE_MCP_ALLOWED_HOSTS")

    if not is_loopback(host) and not allowed:
        raise ConfigError(f"set SYNAPSE_MCP_ALLOWED_HOSTS to the public names of this server to bind {host}")

    return HttpConfig(host=host, port=port or _port(env), token=token, allowed_hosts=allowed)


def read_oauth_config(
    env: Mapping[str, str], host: str | None = None, port: int | None = None
) -> OAuthConfig:
    for name in PERSONAL:
        if env.get(name, "").strip():
            raise ConfigError(f"{name} cannot be set with the oauth transport: many people share this server")

    url = _reachable(env.get("SYNAPSE_URL") or DEFAULT_URL, "SYNAPSE_URL")
    dashboard = env.get("SYNAPSE_MCP_DASHBOARD", "").strip()

    if not dashboard and _origin(url) == _origin(DEFAULT_URL):
        dashboard = DEFAULT_DASHBOARD

    return OAuthConfig(
        url=url,
        issuer=_issuer(env.get("SYNAPSE_MCP_PUBLIC_URL", "")),
        dashboard=_secure(dashboard, "SYNAPSE_MCP_DASHBOARD") if dashboard else "",
        host=host or env.get("SYNAPSE_MCP_HOST") or DEFAULT_HOST,
        port=port or _port(env),
        clients=_list(env, "SYNAPSE_MCP_CLIENTS") or CLIENTS,
    )


def _issuer(value: str) -> str:
    if not value.strip():
        raise ConfigError("set SYNAPSE_MCP_PUBLIC_URL to the public address, such as https://mcp.example.com")

    url = _secure(value, "SYNAPSE_MCP_PUBLIC_URL")
    parts = urlsplit(url)

    if parts.path:
        raise ConfigError("SYNAPSE_MCP_PUBLIC_URL cannot have a path")

    return f"{parts.scheme}://{parts.netloc.lower()}"


def _secure(value: str, name: str) -> str:
    url = parse_url(value, name)

    if not url.startswith("https://") and not is_loopback(urlsplit(url).hostname or ""):
        raise ConfigError(f"{name} needs https")

    return url


def _reachable(value: str, name: str) -> str:
    """HTTPS, or a server of the same machine or private network, such as another container."""
    url = parse_url(value, name)
    host = urlsplit(url).hostname or ""

    return url if "." not in host.strip(".") and ":" not in host or _private(host) else _secure(value, name)


def _private(host: str) -> bool:
    try:
        return ip_address(host).is_private

    except ValueError:
        return False


def _on(env: Mapping[str, str], name: str) -> bool:
    return env.get(name, "").strip() == "1"


def _list(env: Mapping[str, str], name: str) -> tuple[str, ...]:
    values = (value.strip() for value in env.get(name, "").split(","))

    return tuple(value for value in values if value)


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True

    try:
        return ip_address(host).is_loopback

    except ValueError:
        return False


def _secret(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "").strip()

    if not value:
        raise ConfigError(f"{name} is not set")

    return check_token(value, name)


def check_token(value: str, name: str) -> str:
    if not value:
        raise ConfigError(f"{name} is empty")

    if value.startswith("$"):
        raise ConfigError(f"{name} holds a placeholder that the client did not replace")

    if not value.isascii() or not value.isprintable() or " " in value:
        raise ConfigError(f"{name} has characters that a token cannot have")

    return value


def _origin(url: str) -> tuple[str, str, str]:
    parts = urlsplit(url)

    return parts.scheme.lower(), parts.netloc.lower(), parts.path


def parse_url(value: str, name: str = "SYNAPSE_URL") -> str:
    try:
        parts = urlsplit(value.strip())
        valid = parts.scheme in ("http", "https") and parts.hostname and parts.port != 0

    except ValueError:
        valid = False

    if not valid or parts.username or parts.password or parts.query or parts.fragment:
        raise ConfigError(f"{name} must be an address such as {DEFAULT_URL}")

    return value.strip().rstrip("/")


def _files(env: Mapping[str, str]) -> Path | None:
    value = env.get("SYNAPSE_MCP_FILES", "").strip()

    if not value:
        return None

    return _directory(value, "SYNAPSE_MCP_FILES")


def _projects(env: Mapping[str, str]) -> tuple[Path, ...]:
    values = (value.strip() for value in env.get("SYNAPSE_MCP_PROJECTS", "").split(os.pathsep))

    return tuple(_directory(value, "SYNAPSE_MCP_PROJECTS") for value in values if value)


def _directory(value: str, name: str) -> Path:
    path = Path(value).expanduser().resolve()

    if not path.is_dir():
        raise ConfigError(f"{name} is not a directory: {value}")

    return path


def _port(env: Mapping[str, str]) -> int:
    value = env.get("SYNAPSE_MCP_PORT") or str(DEFAULT_PORT)

    if not value.isdecimal() or not 0 < int(value) < 65536:
        raise ConfigError("SYNAPSE_MCP_PORT is not a port")

    return int(value)
