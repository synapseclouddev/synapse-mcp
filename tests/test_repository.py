import os
import shutil
import subprocess
from pathlib import Path

import pytest
from mcp.server import MCPServer

from synapse_mcp.errors import SynapseError
from synapse_mcp.repository import with_checkout
from tests.fake import FakeSynapse
from tests.test_tools import call, refuse

pytestmark = pytest.mark.anyio

COMMIT = "0123456789abcdef0123456789abcdef01234567"


@pytest.mark.parametrize(
    ("repository", "url"),
    [
        ("owner/name", "https://github.com/owner/name.git"),
        ("owner/name.git", "https://github.com/owner/name.git"),
        ("https://gitlab.com/group/sub/name.git", "https://gitlab.com/group/sub/name.git"),
        ("https://git.example.com:8443/name", "https://git.example.com:8443/name"),
        ("ssh://git@git.example.com:22/owner/name", "ssh://git@git.example.com:22/owner/name"),
        ("git@github.com:owner/name.git", "git@github.com:owner/name.git"),
    ],
)
def test_takes_addresses_of_git(repository: str, url: str) -> None:
    assert f"git remote add origin '{url}'" in with_checkout("make", repository, None)


@pytest.mark.parametrize(
    "repository",
    [
        "",
        "name",
        "/srv/code",
        "../code",
        "file:///etc",
        "http://example.com/name",
        "git://example.com/name",
        "ext::sh -c id",
        "fd::17",
        "-owner/name",
        "--upload-pack=id",
        "https://-host/name",
        "ssh://-oProxyCommand=id/name",
        "-oProxyCommand=id@host:name",
        "git@-host:name",
        "git@host:-name",
        "https://token@github.com/owner/name",
        "https://user:secret@github.com/owner/name",
        "ssh://git:secret@github.com/owner/name",
        "https://github.com/owner/name?token=1",
        "https://github.com/owner/name'; id; '",
        "https://github.com/owner/$(id)",
        "https://github.com/owner/name\nid",
        "owner/name\n",
        "https://github.com/" + "a" * 2000,
    ],
)
def test_refuses_other_addresses(repository: str) -> None:
    with pytest.raises(SynapseError, match="repository must be"):
        with_checkout("make", repository, None)


@pytest.mark.parametrize(
    "ref", ["", "-x", "--upload-pack=id", "+main", "main:main", "a b", "x'; id; '", "$(id)", "main\n", "*"]
)
def test_refuses_other_refs(ref: str) -> None:
    with pytest.raises(SynapseError, match="ref must be"):
        with_checkout("make", "owner/name", ref)


async def test_runs_a_command_in_a_repository(server: MCPServer, synapse: FakeSynapse) -> None:
    await call(server, "jobs_run", command="make", repository="owner/name", ref="v1.0", cache="deps")
    task = synapse.tasks[0]

    assert "git fetch -q --depth=1 --no-tags origin 'v1.0'" in task["command"]
    assert task["command"].endswith(") || exit 1\nmake")
    assert task["requires"] == ["git"]
    assert task["cache"] == "deps"
    assert "project" not in task


async def test_an_image_brings_its_own_git(server: MCPServer, synapse: FakeSynapse) -> None:
    await call(server, "jobs_run", command="make", repository="owner/name", image="alpine/git")

    assert "requires" not in synapse.tasks[0]
    assert synapse.tasks[0]["command"].startswith("git config --global --add safe.directory")
    assert ") || exit 1\nchmod -R a+rwX ." in synapse.tasks[0]["command"]


async def test_each_part_of_a_test_run_fetches_the_commit(server: MCPServer, synapse: FakeSynapse) -> None:
    await call(server, "jobs_test", repository="owner/name", ref=COMMIT, parts=2)

    assert [f"origin '{COMMIT}'" in task["command"] for task in synapse.tasks] == [True, True]
    assert [task["requires"] for task in synapse.tasks] == [["git"], ["git"]]
    assert ") || exit 1\nset -e\n" in synapse.tasks[0]["command"]


async def test_each_stage_fetches_the_repository(server: MCPServer, synapse: FakeSynapse) -> None:
    stages = [
        {"name": "build", "command": "make", "requires": ["make"]},
        {"name": "lint", "command": "make lint", "image": "alpine/git"},
    ]

    await call(server, "workflows_run", stages=stages, repository="owner/name", ref="main")
    build, lint = synapse.workflows["wf-1"]["stages"]

    assert build["command"].endswith(") || exit 1\nmake")
    assert build["requires"] == ["make", "git"]
    assert lint["command"].endswith("\nmake lint")
    assert "safe.directory" in lint["command"]
    assert "safe.directory" not in build["command"]
    assert "requires" not in lint


@pytest.mark.parametrize(
    ("arguments", "reason"),
    [
        ({"ref": "main"}, "a ref needs a repository"),
        ({"repository": "owner/name", "folder": "."}, "not both"),
        ({"repository": "owner/name", "project": "a" * 64}, "not both"),
        ({"repository": "owner/name", "return_patch": True}, "return_patch needs"),
        ({"repository": "owner/name", "shell": "cmd"}, "needs the sh shell"),
        ({"repository": "file:///etc"}, "repository must be"),
    ],
)
async def test_refuses_a_repository_that_cannot_run(
    server: MCPServer, synapse: FakeSynapse, arguments: dict[str, object], reason: str
) -> None:
    assert reason in await refuse(server, "jobs_run", command="make", **arguments)
    assert not synapse.requests


@pytest.mark.skipif(os.name == "nt" or not shutil.which("git"), reason="needs sh and git")
@pytest.mark.parametrize("image", [None, "alpine/git"])
@pytest.mark.parametrize("ref", [None, "main", "v1", "commit"])
def test_the_script_checks_out_the_ref(tmp_path: Path, ref: str | None, image: str | None) -> None:
    source, work = tmp_path / "source", tmp_path / "work"
    source.mkdir()
    work.mkdir()

    def git(*arguments: str) -> str:
        identity = ["-c", "user.name=a", "-c", "user.email=a@example.com", "-c", "commit.gpgsign=false"]
        done = subprocess.run(  # noqa: S603
            ["git", *identity, *arguments],  # noqa: S607
            cwd=source,
            check=True,
            capture_output=True,
            text=True,
        )

        return done.stdout.strip()

    git("init", "-q", "-b", "main")
    git("config", "uploadpack.allowReachableSHA1InWant", "true")
    (source / "code.txt").write_text("code\n")
    git("add", "code.txt")
    git("commit", "-q", "-m", "code")
    git("tag", "-a", "v1", "-m", "v1")

    wanted = git("rev-parse", "HEAD") if ref == "commit" else ref
    script = with_checkout("cat code.txt", "owner/name", wanted, image)
    local = script.replace("https://github.com/owner/name.git", source.as_uri())
    local = local.replace("GIT_ALLOW_PROTOCOL=https:ssh", "GIT_ALLOW_PROTOCOL=file")

    env = {**os.environ, "HOME": str(tmp_path)}
    done = subprocess.run(["sh", "-ec", local], cwd=work, env=env, capture_output=True, text=True)  # noqa: S603, S607

    assert done.stdout == "code\n", done.stderr


@pytest.mark.skipif(os.name == "nt" or not shutil.which("git"), reason="needs sh and git")
def test_a_failed_fetch_stops_the_command(tmp_path: Path) -> None:
    script = with_checkout("echo ran", "owner/name", None)
    local = script.replace("https://github.com/owner/name.git", (tmp_path / "missing").as_uri())

    done = subprocess.run(["sh", "-c", local], cwd=tmp_path, capture_output=True, text=True)  # noqa: S603, S607

    assert done.returncode == 1
    assert "ran" not in done.stdout
    assert "transport 'file' not allowed" in done.stderr
