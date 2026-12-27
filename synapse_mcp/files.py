from collections.abc import Sequence
from pathlib import Path

from synapse_mcp.errors import SynapseError


class Files:
    """The only directories of this machine that tools reach. They write only in `root`."""

    def __init__(self, root: Path | None, projects: Sequence[Path] = ()) -> None:
        self._root = root
        self._projects = [*projects, *([root] if root else [])]

    def read(self, name: str, limit: int) -> bytes:
        path = self._resolve(name)

        if not path.is_file():
            raise SynapseError(f"no such file in SYNAPSE_MCP_FILES: {name}")

        with path.open("rb") as file:
            content = file.read(limit + 1)

        if len(content) > limit:
            raise SynapseError(f"{name} is larger than {limit} bytes")

        return content

    def write(self, name: str, content: bytes) -> Path:
        path = self._resolve(name)

        try:
            path.parent.mkdir(parents=True, exist_ok=True)

            with path.open("xb") as file:
                file.write(content)

        except FileExistsError:
            raise SynapseError(f"{name} already exists: choose another name") from None

        except OSError as error:
            raise SynapseError(f"cannot write {name}: {error.strerror}") from None

        return path

    def folder(self, name: str) -> Path:
        """A folder that the user lets tools send."""
        if not self._projects:
            raise SynapseError(
                "folders are off: set SYNAPSE_MCP_PROJECTS to the folders that may be sent, "
                "or run `synapsecloud-mcp push` in the folder and use the project it prints"
            )

        if "\0" in name:
            raise SynapseError("bad folder name")

        path = (self._projects[0] / name).resolve()

        if not any(path.is_relative_to(project) for project in self._projects):
            raise SynapseError(f"{name} is outside SYNAPSE_MCP_PROJECTS")

        return path

    def write_inside(self, folder: str, name: str, content: bytes) -> Path:
        """Save a file whose name comes from the server and may have folders."""
        if any(part in ("", ".", "..") for part in name.split("/")) or "\\" in name or ":" in name:
            raise SynapseError(f"bad output name {name!r}")

        return self.write(f"{folder}/{name}", content)

    def _resolve(self, name: str) -> Path:
        if self._root is None:
            raise SynapseError("file paths are off: set SYNAPSE_MCP_FILES to a directory to allow them")

        if not name or "\0" in name:
            raise SynapseError("bad file name")

        path = (self._root / name).resolve()

        if path == self._root or not path.is_relative_to(self._root):
            raise SynapseError(f"{name} is outside SYNAPSE_MCP_FILES")

        return path
