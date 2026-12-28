import hashlib
import os
import stat
import subprocess
import tempfile
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from synapse_mcp.errors import SynapseError
from synapse_mcp.secrets import (
    certificate_name,
    nested_folder,
    only_certificates,
    secret_content,
    secret_name,
)

MAX_FILES = 10_000
MAX_PATH = 255
BATCH_BYTES = 16 << 20
LENGTH_BYTES = 8
GIT_SECS = 60
JUNCTION_TAG = 0xA0000003
NAMED = "its name is one of a secret"


@dataclass(frozen=True)
class ProjectFile:
    path: str
    sha: str
    size: int
    executable: bool

    def payload(self) -> dict[str, Any]:
        content: dict[str, Any] = {"path": self.path, "sha": self.sha, "size": self.size}

        return {**content, "executable": True} if self.executable else content


@dataclass(frozen=True)
class Folder:
    """The files of a folder that can be sent, and why the others cannot."""

    root: Path
    files: list[ProjectFile]
    left_out: dict[str, str]

    def read(self, file: ProjectFile) -> bytes:
        content = _read(self.root / file.path, file.size)

        if content is None or hashlib.sha256(content).hexdigest() != file.sha:
            raise SynapseError(f"{file.path} changed while it was sent: send the folder again")

        return content


def scan(root: Path, max_file: int) -> Folder:
    """Choose what Git would track, without what looks like a secret."""
    files: list[ProjectFile] = []
    left_out: dict[str, str] = {}

    for path in _listed(root):
        reason = _refused(root, path)

        if reason:
            left_out[path] = reason
            continue

        content = _read(root / path, max_file)

        if content is None:
            left_out[path] = f"larger than {max_file} bytes"
            continue

        secret = secret_content(content)

        if secret:
            left_out[path] = f"has {secret}"
            continue

        if certificate_name(path) and not only_certificates(content):
            left_out[path] = NAMED
            continue

        files.append(
            ProjectFile(
                path=path,
                sha=hashlib.sha256(content).hexdigest(),
                size=len(content),
                executable=os.name != "nt" and bool((root / path).stat().st_mode & stat.S_IXUSR),
            )
        )

    if len(files) > MAX_FILES:
        raise SynapseError(
            f"{len(files)} files are too many, the limit is {MAX_FILES}: ignore some in .gitignore"
        )

    if not files:
        raise SynapseError("the folder has no file to send: it is empty, or Git ignores it")

    return Folder(root, files, left_out)


def batches(files: Sequence[ProjectFile], limit: int) -> Iterator[list[ProjectFile]]:
    """Groups of files that fit in one request. A file that is larger goes alone."""
    group: list[ProjectFile] = []
    size = 0

    for file in files:
        length = LENGTH_BYTES + file.size

        if group and size + length > limit:
            yield group

            group, size = [], 0

        group.append(file)
        size += length

    if group:
        yield group


def pack(contents: Sequence[bytes]) -> bytes:
    """Many files in one body, each after its length."""
    return b"".join(len(content).to_bytes(LENGTH_BYTES, "big") + content for content in contents)


def _refused(root: Path, path: str) -> str | None:
    if not _portable(path):
        return "its name does not work on every system"

    if nested_folder(root / path) or (secret_name(path) and not certificate_name(path)):
        return NAMED

    current = root

    for part in path.rstrip("/").split("/"):
        current = current / part

        if _is_link(current):
            return "it is a link"

    if current.is_dir():
        return "it is another repository"

    return None


def _is_link(path: Path) -> bool:
    """A symbolic link, or a Windows junction, which Git lists as a plain folder."""
    return path.is_symlink() or getattr(path.lstat(), "st_reparse_tag", 0) == JUNCTION_TAG


def _portable(path: str) -> bool:
    try:
        size = len(path.encode())

    except UnicodeEncodeError:
        return False

    return size <= MAX_PATH and "\\" not in path and ":" not in path


def _read(path: Path, limit: int) -> bytes | None:
    try:
        with path.open("rb") as file:
            content = file.read(limit + 1)

    except OSError as error:
        raise SynapseError(f"cannot read {path.name}: {error.strerror}") from None

    return content if len(content) <= limit else None


def _listed(root: Path) -> list[str]:
    names = ["ls-files", "-z", "--others", "--exclude-standard"]

    if _git(root, "rev-parse", "--is-inside-work-tree") is not None:
        output = _git(root, *names, "--cached")

    else:
        with tempfile.TemporaryDirectory() as empty:
            _git(root, "init", "--quiet", empty)
            output = _git(root, f"--git-dir={empty}/.git", f"--work-tree={root}", *names)

    if output is None:
        raise SynapseError(f"git cannot list the files of {root}")

    paths = {os.fsdecode(name) for name in output.split(b"\0") if name}

    return sorted(path for path in paths if os.path.lexists(root / path))


def _git(root: Path, *arguments: str) -> bytes | None:
    hidden = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}

    try:
        done = subprocess.run(  # noqa: S603
            ["git", "-c", "core.fsmonitor=false", *arguments],  # noqa: S607
            cwd=root,
            env=hidden,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=GIT_SECS,
        )

    except FileNotFoundError:
        raise SynapseError("git is not installed here, and it chooses the files of a folder") from None

    except subprocess.TimeoutExpired:
        raise SynapseError(f"git took more than {GIT_SECS} seconds to list the files") from None

    return done.stdout if done.returncode == 0 else None
