from collections.abc import Iterator
from pathlib import Path

import keyring
import pytest
from mcp.server import MCPServer

from synapse_mcp.cluster import Cluster
from synapse_mcp.files import Files
from synapse_mcp.server import create_server
from synapse_mcp.tools.common import Containers
from tests.fake import TOKEN, FakeSynapse
from tests.keychain import MemoryKeychain


@pytest.fixture(autouse=True)
def keychain() -> Iterator[MemoryKeychain]:
    previous = keyring.get_keyring()
    memory = MemoryKeychain()
    keyring.set_keyring(memory)

    yield memory

    keyring.set_keyring(previous)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def synapse() -> FakeSynapse:
    return FakeSynapse()


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "files"
    path.mkdir()

    return path


@pytest.fixture
def server(synapse: FakeSynapse, root: Path) -> MCPServer:
    cluster = Cluster("http://synapse.test", TOKEN, transport=synapse.transport())

    return create_server(cluster, Files(root), containers=Containers(outside=True))
