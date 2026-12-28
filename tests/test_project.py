import hashlib
import os
import subprocess
from pathlib import Path, PurePosixPath
from typing import Any

import httpx2
import pytest
from mcp.server import MCPServer

from synapse_mcp import account
from synapse_mcp.cluster import Cluster
from synapse_mcp.config import read_config, read_oauth_config
from synapse_mcp.errors import ConfigError, SynapseError
from synapse_mcp.files import Files
from synapse_mcp.project import scan
from synapse_mcp.secrets import secret_content, secret_folder, secret_name
from synapse_mcp.server import create_server
from synapse_mcp.store import Store
from tests.fake import TOKEN, FakeSynapse
from tests.links import link
from tests.test_tools import call, refuse

pytestmark = pytest.mark.anyio

LIMIT = 1 << 20


def git(folder: Path, *arguments: str) -> None:
    subprocess.run(["git", *arguments], cwd=folder, check=True, capture_output=True)  # noqa: S607


def write(folder: Path, files: dict[str, str]) -> None:
    for name, content in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)


def names(folder: Path) -> list[str]:
    return [file.path for file in scan(folder, LIMIT).files]


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    path = tmp_path / "project"
    path.mkdir()
    write(path, {"main.py": "print(1)", "src/lib.py": "x = 1", ".gitignore": "dist/\n", "dist/a.whl": "a"})

    return path


@pytest.fixture
def server(synapse: FakeSynapse, root: Path, folder: Path) -> MCPServer:
    cluster = Cluster("http://synapse.test", TOKEN, transport=synapse.transport())

    return create_server(cluster, Files(root, [folder]))


@pytest.mark.parametrize("repository", [True, False])
async def test_git_chooses_the_files(folder: Path, repository: bool) -> None:
    if repository:
        git(folder, "init", "--quiet")

    assert names(folder) == [".gitignore", "main.py", "src/lib.py"]
    assert (folder / ".git").exists() is repository


async def test_a_folder_of_a_repository_is_sent_alone(folder: Path) -> None:
    git(folder, "init", "--quiet")
    git(folder, "add", "--all")
    (folder / "src/new.py").write_text("new")

    assert names(folder / "src") == ["lib.py", "new.py"]


async def test_a_deleted_file_is_not_sent(folder: Path) -> None:
    git(folder, "init", "--quiet")
    git(folder, "add", "--all")
    (folder / "main.py").unlink()

    assert names(folder) == [".gitignore", "src/lib.py"]


async def test_secrets_stay_here_even_when_git_tracks_them(folder: Path) -> None:
    key = "-----BEGIN RSA PRIVATE " + "KEY-----\n" + "MIIEpAIBAAKCAQEAabcdefgh" * 2
    write(folder, {".env": "A=1", ".env.example": "A=", "deploy/id_ed25519": "x", "notes.txt": key})
    (folder / "big.bin").write_bytes(b"0" * (LIMIT + 1))
    (folder.parent / "outside").mkdir()
    (folder.parent / "outside/private.txt").write_text("private")
    link(folder / "link", folder.parent / "outside")
    git(folder, "init", "--quiet")
    git(folder, "add", "--all")
    git(folder, "init", "--quiet", "inner")

    found = scan(folder, LIMIT)

    assert [file.path for file in found.files] == [".env.example", ".gitignore", "main.py", "src/lib.py"]
    behind = [path for path in found.left_out if path == "link" or path.startswith("link/")]

    assert behind
    assert {found.left_out.pop(path) for path in behind} == {"it is a link"}
    assert found.left_out == {
        ".env": "its name is one of a secret",
        "deploy/id_ed25519": "its name is one of a secret",
        "notes.txt": "has a private key",
        "big.bin": f"larger than {LIMIT} bytes",
        "inner/": "it is another repository",
    }


@pytest.mark.parametrize(
    ("path", "secret"),
    [
        (".env.production", True),
        ("a/.ssh/config", True),
        (".config/gcloud/settings.db", True),
        ("home/.config/gcloud/settings.db", True),
        ("src/gcloud/client.py", False),
        ("Server.PEM", True),
        ("infra/prod.tfvars", True),
        ("id_rsa.pub", False),
        ("config.env.template", False),
        ("src/environment.ts", False),
        ("src/keys.py", False),
    ],
)
async def test_names_of_secrets(path: str, secret: bool) -> None:
    assert secret_name(path) is secret


def pem(*kinds: str) -> str:
    return "".join(f"-----BEGIN {kind}-----\n{'MIIB' * 12}\n-----END {kind}-----\n" for kind in kinds)


@pytest.mark.parametrize(
    ("name", "content", "reason"),
    [
        ("certs/root.pem", pem("CERTIFICATE"), None),
        ("certs/Bundle.PEM", "# roots\n" + pem("CERTIFICATE", "X509 CRL", "PUBLIC KEY"), None),
        ("certs/both.pem", pem("CERTIFICATE", "PRIVATE " + "KEY"), "has a private key"),
        ("certs/short.pem", "-----BEGIN PRIVATE " + "KEY-----\nAA\n", "its name is one of a secret"),
        (
            "certs/cut.pem",
            pem("CERTIFICATE") + "BEGIN RSA PRIVATE " + "KEY\nAA\n",
            "its name is one of a secret",
        ),
        ("certs/other.pem", pem("CERTIFICATE", "SOMETHING"), "its name is one of a secret"),
        ("certs/empty.pem", "", "its name is one of a secret"),
        ("id_rsa.pem", pem("CERTIFICATE"), "its name is one of a secret"),
        (".aws/root.pem", pem("CERTIFICATE"), "its name is one of a secret"),
        ("server.key", pem("CERTIFICATE"), "its name is one of a secret"),
    ],
)
async def test_only_public_certificates_travel(
    folder: Path, name: str, content: str, reason: str | None
) -> None:
    write(folder, {name: content})

    found = scan(folder, LIMIT)

    assert found.left_out.get(name) == reason
    assert (name in [file.path for file in found.files]) is (reason is None)


@pytest.mark.parametrize(
    ("path", "secret"),
    [
        ("/home/ana/.config/gcloud", True),
        ("/home/ana/.config/GCloud/logs", True),
        ("/home/ana/.config", False),
        ("/home/ana/gcloud", False),
    ],
)
async def test_folders_of_credentials(path: str, secret: bool) -> None:
    assert secret_folder(PurePosixPath(path)) is secret


async def test_a_folder_of_configurations_leaves_out_gcloud(tmp_path: Path) -> None:
    root = tmp_path / ".config"
    (root / "gcloud").mkdir(parents=True)
    (root / "gcloud" / "settings.db").write_text("a")
    (root / "app.toml").write_text("a")

    found = scan(root, LIMIT)

    assert [file.path for file in found.files] == ["app.toml"]
    assert found.left_out == {"gcloud/settings.db": "its name is one of a secret"}


async def test_contents_of_secrets() -> None:
    assert secret_content(b"key = 'AKIA" + b"Q" * 16 + b"'") == "an AWS key"

    for kind in (b"admin", b"join", b"session", b"session_app", b"key"):
        assert secret_content(b"syn_" + kind + b"_" + b"a" * 64) == "a Synapse token"

    assert secret_content(b"AKIAIOSFODNN7EXAMPLE") is None
    assert secret_content(b"-----BEGIN PRIVATE KEY----- starts a key") is None


async def test_an_empty_folder_is_refused(tmp_path: Path) -> None:
    (tmp_path / "empty").mkdir()

    with pytest.raises(SynapseError, match="no file to send"):
        scan(tmp_path / "empty", LIMIT)


async def test_a_file_that_changes_is_not_sent(folder: Path) -> None:
    found = scan(folder, LIMIT)
    (folder / "main.py").write_text("print(2)")

    with pytest.raises(SynapseError, match=r"main.py changed"):
        found.read(found.files[1])


async def test_runs_in_a_folder_and_sends_only_changes(
    server: MCPServer, synapse: FakeSynapse, folder: Path
) -> None:
    (folder / "main.py").chmod(0o755)
    (folder / ".env").write_text("A=1")
    (folder / "long.txt").write_text("0" * 60)

    arguments: dict[str, Any] = {
        "command": "make",
        "folder": ".",
        "artifacts": ["dist/*"],
        "return_patch": True,
    }
    first = await call(server, "jobs_run", **arguments)
    task = synapse.tasks[0]

    assert first["sent"]["files_sent"] == first["sent"]["files"] == 4
    assert first["sent"]["left_out"] == {".env": "its name is one of a secret"}
    assert (task["project"], task["artifacts"], task["patch"]) == (first["sent"]["project"], ["dist/*"], True)
    assert len(synapse.uploads) > 1

    sent = {file["path"]: file for file in synapse.projects[task["project"]]}

    assert sent["main.py"].get("executable", False) is (os.name != "nt")
    assert "executable" not in sent["long.txt"]
    assert sent["src/lib.py"]["sha"] == hashlib.sha256(b"x = 1").hexdigest()

    (folder / "main.py").write_text("print(2)")
    synapse.uploads.clear()
    second = await call(server, "jobs_run", **arguments)

    assert (second["sent"]["files_sent"], synapse.uploads) == (1, [16])
    assert second["sent"]["project"] != first["sent"]["project"]


async def test_every_stage_takes_the_project(server: MCPServer, synapse: FakeSynapse) -> None:
    stages = [{"name": "a", "command": "make", "artifacts": ["*.xml"]}, {"name": "b", "command": "make"}]
    answer = await call(server, "workflows_run", stages=stages, folder="src")
    sent = synapse.workflows["wf-1"]["stages"]

    assert [stage["project"] for stage in sent] == [answer["sent"]["project"]] * 2
    assert sent[0]["artifacts"] == ["*.xml"]
    assert "artifacts" not in sent[1]


async def test_a_project_sent_before_needs_no_folder(server: MCPServer, synapse: FakeSynapse) -> None:
    answer = await call(server, "jobs_run", command="make", project="d" * 64)

    assert synapse.tasks[0]["project"] == "d" * 64
    assert "sent" not in answer

    await refuse(server, "jobs_run", command="make", project="d" * 64, folder=".")
    await refuse(server, "jobs_run", command="make", project="../x")

    assert len(synapse.tasks) == 1


async def test_a_plain_command_has_no_new_fields(server: MCPServer, synapse: FakeSynapse) -> None:
    await call(server, "jobs_run", command="true")

    assert not {"project", "artifacts", "patch"} & set(synapse.tasks[0])


async def test_only_the_named_folders_are_sent(server: MCPServer, synapse: FakeSynapse, folder: Path) -> None:
    link(folder / "out", folder.parent)

    for name in ("..", "/etc", "out", "a\0b"):
        await refuse(server, "jobs_run", command="make", folder=name)

    assert not synapse.requests

    hosted = create_server(Cluster("http://synapse.test", TOKEN, transport=synapse.transport()), Files(None))

    assert "synapsecloud-mcp push" in await refuse(hosted, "jobs_run", command="make", folder=".")


def local_server(synapse: FakeSynapse, projects: tuple[Path, ...] = ()) -> MCPServer:
    cluster = Cluster("http://synapse.test", TOKEN, transport=synapse.transport())

    return create_server(cluster, Files(None, projects, local=True))


@pytest.mark.parametrize("form", ["absolute", "home", "relative"])
async def test_the_local_server_sends_any_folder(
    synapse: FakeSynapse, folder: Path, monkeypatch: pytest.MonkeyPatch, form: str
) -> None:
    monkeypatch.setenv("HOME", str(folder.parent))
    monkeypatch.setenv("USERPROFILE", str(folder.parent))
    monkeypatch.chdir(folder.parent)
    name = {"absolute": str(folder), "home": "~/project", "relative": "project"}[form]

    answer = await call(local_server(synapse), "jobs_run", command="make", folder=name)

    assert answer["sent"]["files"] == 3


async def test_the_local_server_keeps_the_named_limit(synapse: FakeSynapse, folder: Path) -> None:
    server = local_server(synapse, (folder / "src",))

    assert "outside" in await refuse(server, "jobs_run", command="make", folder=str(folder))
    assert not synapse.requests


@pytest.mark.parametrize("name", [".ssh", ".aws/sso", ".SSH", "link"])
async def test_directories_of_credentials_are_not_sent(
    synapse: FakeSynapse, tmp_path: Path, name: str
) -> None:
    write(tmp_path, {".ssh/config": "x", ".aws/sso/config": "x", ".SSH/config": "x"})
    link(tmp_path / "link", tmp_path / ".ssh")

    message = await refuse(local_server(synapse), "jobs_run", command="make", folder=str(tmp_path / name))

    assert "credentials" in message
    assert not synapse.requests


async def test_the_local_server_leaves_secrets_out(synapse: FakeSynapse, folder: Path) -> None:
    write(folder, {".env": "A=1", ".aws/config": "x"})

    answer = await call(local_server(synapse), "jobs_run", command="make", folder=str(folder))

    assert set(answer["sent"]["left_out"]) == {".env", ".aws/config"}


async def test_a_server_for_others_says_what_to_do(synapse: FakeSynapse, folder: Path) -> None:
    cluster = Cluster("http://synapse.test", TOKEN, transport=synapse.transport())
    server = create_server(cluster, Files(None))

    message = await refuse(server, "jobs_run", command="make", folder=str(folder))

    assert "install the local server" in message
    assert "uvx synapsecloud-mcp push" in message
    assert not synapse.requests


async def test_an_old_server_is_named(server: MCPServer, synapse: FakeSynapse) -> None:
    synapse.failures = [httpx2.Response(200, json={}), httpx2.Response(404)]

    assert "too old" in await refuse(server, "jobs_run", command="make", folder=".")


async def test_cancels_a_job(server: MCPServer, synapse: FakeSynapse) -> None:
    synapse.status = "running"
    job = await call(server, "jobs_run", command="sleep 60", wait_secs=0)
    cancelled = await call(server, "jobs_cancel", job_id=job["job_id"])

    assert synapse.cancelled == [job["job_id"]]
    assert (cancelled["finished"], cancelled["failed"]) == (True, 1)


async def test_saves_the_files_of_a_job(server: MCPServer, synapse: FakeSynapse, root: Path) -> None:
    synapse.outputs = {"dist/a.whl": b"a", "changes.patch": b"p"}
    job = await call(server, "jobs_run", command="make")
    answer = await call(server, "jobs_save", job_id=job["job_id"], path="result")

    assert answer["files"] == [str(root / "result/dist/a.whl"), str(root / "result/changes.patch")]
    assert (root / "result/dist/a.whl").read_bytes() == b"a"

    synapse.outputs = {"../../x": b"x"}

    assert "bad output name" in await refuse(server, "jobs_save", job_id=job["job_id"], path="other")


async def test_projects_come_from_the_environment(folder: Path) -> None:
    config = read_config({"SYNAPSE_TOKEN": TOKEN, "SYNAPSE_MCP_PROJECTS": str(folder)})

    assert config.projects == (folder.resolve(),)

    with pytest.raises(ConfigError, match="SYNAPSE_MCP_PROJECTS"):
        read_config({"SYNAPSE_TOKEN": TOKEN, "SYNAPSE_MCP_PROJECTS": str(folder / "main.py")})

    with pytest.raises(ConfigError, match="SYNAPSE_MCP_PROJECTS"):
        read_oauth_config({"SYNAPSE_MCP_PROJECTS": "/", "SYNAPSE_MCP_PUBLIC_URL": "https://mcp.example.com"})


def test_push_prints_only_the_project(
    synapse: FakeSynapse, folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (folder / ".env").write_text("A=1")
    env = {"SYNAPSE_TOKEN": TOKEN, "SYNAPSE_URL": "http://127.0.0.1:7878"}
    account.push(str(folder), env, Store(env), synapse.transport())
    printed = capsys.readouterr()

    assert printed.out.split() == list(synapse.projects)
    assert "Left out .env" in printed.err
    assert "Left out in all: 1." in printed.err
