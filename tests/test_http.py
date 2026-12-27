from typing import Any

import httpx2
import pytest
from mcp.server import MCPServer
from starlette.testclient import TestClient

from synapse_mcp.config import HttpConfig
from synapse_mcp.http import create_app

TOKEN = "g" * 40
LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
ACCEPT = {"Accept": "application/json, text/event-stream"}


def post(server: MCPServer, headers: dict[str, str], host: str = "127.0.0.1:8765") -> Any:
    config = HttpConfig("127.0.0.1", 8765, TOKEN, ("mcp.example.com",))

    with TestClient(create_app(server, config), base_url=f"http://{host}") as client:
        return client.post("/mcp", json=LIST, headers={**ACCEPT, **headers})


@pytest.mark.parametrize("value", ["", TOKEN, "Bearer", f"Bearer {TOKEN}x", f"Basic {TOKEN}", "Bearer \xe9"])
def test_refuses_without_the_token(server: MCPServer, value: str) -> None:
    config = HttpConfig("127.0.0.1", 8765, TOKEN)

    with TestClient(create_app(server, config), base_url="http://127.0.0.1:8765") as client:
        response = client.post(
            "/mcp", json=LIST, headers=httpx2.Headers({"Authorization": value}, encoding="latin-1")
        )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert TOKEN not in response.text


@pytest.mark.parametrize("host", ["127.0.0.1:8765", "mcp.example.com"])
def test_answers_with_the_token(server: MCPServer, host: str) -> None:
    response = post(server, {"Authorization": f"Bearer {TOKEN}"}, host)

    assert response.status_code == 200
    assert len(response.json()["result"]["tools"]) == 13


def test_refuses_another_name(server: MCPServer) -> None:
    assert post(server, {"Authorization": f"Bearer {TOKEN}"}, "evil.example").status_code == 421


def test_refuses_a_web_page(server: MCPServer) -> None:
    headers = {"Authorization": f"Bearer {TOKEN}", "Origin": "https://evil.example"}

    assert post(server, headers).status_code == 403
