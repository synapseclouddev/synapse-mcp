import hashlib
import json
from typing import Any
from urllib.parse import unquote

import httpx2

TOKEN = "syn_admin_" + "a" * 64
SESSION = "syn_session_" + "b" * 64
KEY = "syn_key_" + "d" * 64
LOG = "hello\n"
TIMES = {"created_ms": 1, "started_ms": 2, "finished_ms": 3}
NODE_KEY = "0123456789ab"
JOIN = "syn_join_" + "c" * 64
CLUSTER = {
    "id": "abc",
    "email": "owner@example.com",
    "join_token": JOIN,
    "nodes": 1,
    "max_nodes": 50,
    "storage_bytes": 0,
    "max_storage_bytes": 1024,
    "max_upload_bytes": 64,
    "retention_secs": 86400,
}


class FakeSynapse:
    """Answers as a Synapse server whose machines finish every task at once."""

    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.tasks: list[dict[str, Any]] = []
        self.inputs: dict[tuple[int, str], bytes] = {}
        self.ready: list[int] = []
        self.workflows: dict[str, dict[str, Any]] = {}
        self.outputs: dict[str, bytes] = {"out.txt": b"done", "out.bin": b"\xff\x00"}
        self.status = "done"
        self.waiting: dict[str, Any] = {}
        self.failures: list[httpx2.Response | Exception] = []
        self.drained: dict[str, bool] = {}
        self.installed: list[tuple[str, str]] = []
        self.revoked: list[str] = []
        self.node: dict[str, Any] = {}
        self.files: dict[str, bytes] = {}
        self.storage_left: int | None = None
        self.freed: list[str] = []
        self.frees = True
        self.uploads: list[int] = []
        self.projects: dict[str, list[dict[str, Any]]] = {}
        self.cancelled: list[str] = []
        self.limit = 64
        self.application: dict[str, Any] = {}
        self.translation: dict[str, Any] | None = None
        self.translated: list[dict[str, Any]] = []

    def transport(self) -> httpx2.MockTransport:
        return httpx2.MockTransport(self.answer)

    def answer(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)

        if self.failures:
            failure = self.failures.pop(0)

            if isinstance(failure, Exception):
                raise failure

            return failure

        if request.url.path == "/v1/sessions":
            return httpx2.Response(200, json={"token": SESSION, "expires_secs": 604800})

        if request.headers.get("authorization") not in (
            f"Bearer {TOKEN}",
            f"Bearer {SESSION}",
            f"Bearer {KEY}",
        ):
            return httpx2.Response(401, text="unauthorized")

        path = request.url.raw_path.decode().partition("?")[0]
        parts = [unquote(part) for part in path.split("/") if part][1:]

        match request.method, parts:
            case "GET", ["cluster"]:
                return httpx2.Response(
                    200, json={**CLUSTER, "max_upload_bytes": self.limit, **self.application}
                )

            case "POST", ["nodes", key, "drain" | "resume" as action] if key == NODE_KEY:
                self.drained[key] = action == "drain"

                return httpx2.Response(200)

            case "POST", ["nodes", key, "install"] if key == NODE_KEY:
                self.installed.append((key, json.loads(request.content)["tool"]))

                return httpx2.Response(200)

            case "POST", ["nodes", key, "revoke"] if key == NODE_KEY:
                self.revoked.append(key)

                return httpx2.Response(200)

            case "POST", ["sessions", "end"]:
                return httpx2.Response(200)

            case "GET", ["nodes"]:
                node = {"name": "desk", "state": "online", "shell": True, "history": [1], "reputation": []}

                return httpx2.Response(200, json=[{**node, **self.node}])

            case "POST", ["files", "missing"]:
                shas = json.loads(request.content)["shas"]

                return httpx2.Response(200, json={"missing": [sha for sha in shas if sha not in self.files]})

            case "PUT", ["files"]:
                return self.receive(request.content)

            case "PUT", ["projects"]:
                files = json.loads(request.content)["files"]

                if any(file["sha"] not in self.files for file in files):
                    return httpx2.Response(422, text="a file of the project was not uploaded")

                project = hashlib.sha256(request.content).hexdigest()
                self.projects[project] = files

                return httpx2.Response(200, json={"project": project})

            case "PUT", ["modules"]:
                return httpx2.Response(200, json={"sha": "b" * 64})

            case "POST", ["tasks"]:
                task = json.loads(request.content)
                key = task.get("request_key")

                for number, kept in enumerate(self.tasks, 1):
                    if key and kept.get("request_key") == key:
                        if kept != task:
                            return httpx2.Response(409, text="this request key was used for something else")

                        return httpx2.Response(200, json={"task_id": number, "repeated": True})

                self.tasks.append(task)

                return httpx2.Response(200, json={"task_id": len(self.tasks), **self.room()})

            case "PUT", ["tasks", task, "inputs", name]:
                self.inputs[int(task), name] = request.content

                return httpx2.Response(200)

            case "POST", ["tasks", task, "ready"] if int(task) in self.ready:
                return httpx2.Response(409, text="the task was already sent")

            case "POST", ["tasks", task, "ready"]:
                self.ready.append(int(task))

                return httpx2.Response(200)

            case "GET", ["tasks", task, "outputs", name] if name in self.outputs:
                return httpx2.Response(200, content=self.outputs[name])

            case "GET", ["tasks", task]:
                detail = {"task_id": int(task), "outputs": sorted(self.outputs), "events": [], "nodes": []}

                if self.status == "pending":
                    detail |= self.waiting

                if self.status == "running":
                    detail |= {"agent": "desk", "events": [{"at_ms": 1, "kind": "started"}]}

                return httpx2.Response(200, json=detail)

            case "POST", ["jobs", job, "cancel"]:
                self.cancelled.append(job)
                self.status = "failed"

                return httpx2.Response(200)

            case "GET", ["jobs", job]:
                return httpx2.Response(200, json=self.job(job))

            case "GET", ["history", _, "tasks", _, "log"]:
                return httpx2.Response(200, json={"start": 0, "end": 6, "first": 0, "total": 6, "text": LOG})

            case "GET", ["history", job] if any(task["job_id"] == job for task in self.tasks):
                return httpx2.Response(200, json={"id": job, **TIMES, "now": 9})

            case "GET", ["history"]:
                return httpx2.Response(200, json={"items": [], "query": dict(request.url.params)})

            case "POST", ["workflows", "translate"] if self.translation is not None:
                self.translated.append(json.loads(request.content))

                return httpx2.Response(200, json=self.translation)

            case "POST", ["workflows"]:
                name = f"wf-{len(self.workflows) + 1}"
                self.workflows[name] = {"id": name, "status": "running", **json.loads(request.content)}

                return httpx2.Response(200, json={"id": name, **self.room()})

            case "GET", ["workflows"]:
                return httpx2.Response(200, json=list(self.workflows.values()))

            case "GET", ["workflows", name] if name in self.workflows:
                return httpx2.Response(200, json=self.workflows[name])

            case "POST", ["workflows", name, "cancel"] if name in self.workflows:
                self.workflows[name]["status"] = "cancelled"

                return httpx2.Response(200)

            case "DELETE", ["jobs" | "workflows", name, "files"] if self.frees:
                if self.status == "running":
                    return httpx2.Response(409, text="the work has not ended")

                self.freed.append(name)

                return httpx2.Response(200, json={"freed_bytes": 64})

        return httpx2.Response(404, text="not found")

    def room(self) -> dict[str, int]:
        return {} if self.storage_left is None else {"storage_left_bytes": self.storage_left}

    def receive(self, body: bytes) -> httpx2.Response:
        if len(body) > max(self.limit, 8 + int.from_bytes(body[:8], "big")):
            return httpx2.Response(413)

        self.uploads.append(len(body))

        while body:
            size = 8 + int.from_bytes(body[:8], "big")
            content, body = body[8:size], body[size:]
            self.files[hashlib.sha256(content).hexdigest()] = content

        return httpx2.Response(200, json={"shas": []})

    def job(self, job_id: str) -> dict[str, Any]:
        tasks = [
            {"task_id": number, "status": self.status, "outputs": list(self.outputs), "log": True}
            for number, task in enumerate(self.tasks, 1)
            if task["job_id"] == job_id
        ]
        counts = dict.fromkeys(("staging", "pending", "running", "done", "failed"), 0)

        for task in tasks:
            counts[str(task["status"])] += 1

        return {"job_id": job_id, "total": len(tasks), **counts, "tasks": tasks}
