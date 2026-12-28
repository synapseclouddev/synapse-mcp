import os
from collections.abc import Sequence
from pathlib import Path

from synapse_mcp.errors import SynapseError
from synapse_mcp.secrets import secret_folder


class Files:
    """What tools reach of this machine. They write only in `root`.

    With `local`, and no `projects`, they send any folder that the user can read.
    """

    def __init__(self, root: Path | None, projects: Sequence[Path] = (), *, local: bool = False) -> None:
        self._root = root
        self._open = local and not projects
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
        """A folder that tools may send."""
        if not self._open and not self._projects:
            raise SynapseError(
                "this server does not read folders for you, and a hosted server cannot read your computer: "
                "install the local server (`uvx synapsecloud-mcp`), or run "
                "`uvx synapsecloud-mcp push /path/to/folder` on the computer that has it and give the id it "
                "prints as project. Whoever runs an HTTP server can name folders in SYNAPSE_MCP_PROJECTS"
            )

        if "\0" in name:
            raise SynapseError("bad folder name")

        if self._open:
            return _any_folder(name)

        path = (self._projects[0] / os.path.expanduser(name)).resolve()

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


def _any_folder(name: str) -> Path:
    given = Path(os.path.expanduser(name)).absolute()
    path = given.resolve()

    if secret_folder(given) or secret_folder(path):
        raise SynapseError(f"{name} is a directory of credentials: it is never sent")

    if path.is_dir() and not os.access(path, os.R_OK | os.X_OK):
        raise SynapseError(f"you cannot read the folder {name}")

    return path
