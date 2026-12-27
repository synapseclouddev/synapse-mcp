import pytest

from synapse_mcp.client import Client
from tests.fake import TOKEN


@pytest.mark.parametrize(
    ("url", "proxied"),
    [
        ("http://127.0.0.1:7878", False),
        ("http://localhost:7878", False),
        ("http://[::1]:7878", False),
        ("https://synapse.example.com", True),
    ],
)
def test_a_proxy_does_not_see_local_requests(url: str, proxied: bool) -> None:
    assert Client(url, TOKEN)._http.trust_env is proxied
