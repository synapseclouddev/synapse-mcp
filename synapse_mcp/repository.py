"""Puts the code of a Git repository where a command starts, on the machine that runs it."""

import re
from typing import TypeVar

from synapse_mcp.errors import SynapseError
from synapse_mcp.models import Placement

HOST = r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,252}[A-Za-z0-9])?(?::[0-9]{1,5})?"
USER = r"[A-Za-z0-9_][A-Za-z0-9._-]*"
PATH = r"[A-Za-z0-9_~.][A-Za-z0-9._~+-]*(?:/[A-Za-z0-9._~+-]+)*/?"
SHORT = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+")
URLS = (
    re.compile(rf"https://{HOST}/{PATH}"),
    re.compile(rf"ssh://(?:{USER}@)?{HOST}/{PATH}"),
    re.compile(rf"{USER}@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?:/?{PATH}"),
)
REF = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._/+@-]{0,254}")
MAX_URL = 2000
Placed = TypeVar("Placed", bound=Placement)
OPEN = "chmod -R a+rwX . 2>/dev/null || :\n"
TRUST = """git config --global --add safe.directory "$PWD" 2>/dev/null || :
trap "chmod -R a+rwX '$PWD' 2>/dev/null || :" EXIT
"""

FETCH = """(
  unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE
  export GIT_TERMINAL_PROMPT=0 GCM_INTERACTIVE=never GIT_ALLOW_PROTOCOL=https:ssh GIT_LFS_SKIP_SMUDGE=1
  [ -n "${{GIT_SSH_COMMAND:-}}${{GIT_SSH:-}}" ] || git config core.sshCommand > /dev/null ||
    export GIT_SSH_COMMAND='ssh -o BatchMode=yes'
  git init -q . && git config core.autocrlf false && git config core.longpaths true &&
    git remote add origin '{url}' &&
    git fetch -q --depth=1 --no-tags origin '{ref}' && git checkout -q --detach FETCH_HEAD
) || exit 1
"""


def check_source(repository: str | None, ref: str | None, project: str | None, patch: bool) -> None:
    if repository is None:
        if ref is not None:
            raise SynapseError("a ref needs a repository")

        return

    if project is not None:
        raise SynapseError("give repository or a project folder, not both")

    if patch:
        raise SynapseError("return_patch needs a folder or a project: with a repository, return artifacts")


def with_checkout(
    command: str, repository: str | None, ref: str | None, image: str | None = None, shell: str = "sh"
) -> str:
    """The command, after a shallow fetch of `ref` into the empty directory it starts in.

    A container may run as another user than the owner of the directory: Git is told to trust it, and the copy
    is opened to the machine, which deletes it.
    """
    if repository is None:
        return command

    if shell != "sh":
        raise SynapseError("a repository needs the sh shell")

    fetch = FETCH.format(url=_url(repository), ref=_ref(ref))

    if image:
        return TRUST + fetch + OPEN + command

    return fetch + command


def with_git(placement: Placed, repository: str | None, image: str | None) -> Placed:
    """Without an image, only a machine that has Git may take the work."""
    if repository is None or image or "git" in placement.requires:
        return placement

    return placement.model_copy(update={"requires": [*placement.requires, "git"]})


def _url(repository: str) -> str:
    if len(repository) <= MAX_URL:
        if SHORT.fullmatch(repository):
            return f"https://github.com/{repository.removesuffix('.git')}.git"

        if any(url.fullmatch(repository) for url in URLS):
            return repository

    raise SynapseError(
        "the repository must be owner/name on GitHub, or an https or ssh address of Git, "
        "without a password or a token in it"
    )


def _ref(ref: str | None) -> str:
    if ref is None:
        return "HEAD"

    if not REF.fullmatch(ref):
        raise SynapseError("the ref must be a branch, a tag or a full commit hash")

    return ref
