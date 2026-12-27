import json
from typing import Any

import httpx2

TOKEN = "syn_admin_" + "a" * 64
SESSION = "syn_session_" + "b" * 64
LOG = "hello\n"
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
        self.failures: list[httpx2.Response | Exception] = []
        self.drained: dict[str, bool] = {}
        self.revoked: list[str] = []
        self.passwords: list[dict[str, str]] = []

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

        if request.url.path == "/v1/password/forgot":
            return httpx2.Response(202)

        if request.url.path == "/v1/password/reset":
            self.passwords.append(json.loads(request.content))

            return httpx2.Response(200)

        if request.headers.get("authorization") not in (f"Bearer {TOKEN}", f"Bearer {SESSION}"):
            return httpx2.Response(401, text="unauthorized")

        parts = [part for part in request.url.path.split("/") if part][1:]

        match request.method, parts:
            case "GET", ["cluster"]:
                return httpx2.Response(200, json=CLUSTER)

            case "POST", ["password"]:
                self.passwords.append(json.loads(request.content))

                return httpx2.Response(200)

            case "POST", ["nodes", key, "drain" | "resume" as action] if key == NODE_KEY:
                self.drained[key] = action == "drain"

                return httpx2.Response(200)

            case "POST", ["nodes", key, "revoke"] if key == NODE_KEY:
                self.revoked.append(key)

                return httpx2.Response(200)

            case "POST", ["sessions", "end"]:
                return httpx2.Response(200)

            case "GET", ["nodes"]:
                node = {"name": "desk", "state": "online", "shell": True, "history": [1], "reputation": []}

                return httpx2.Response(200, json=[node])

            case "PUT", ["modules"]:
                return httpx2.Response(200, json={"sha": "b" * 64})

            case "POST", ["tasks"]:
                self.tasks.append(json.loads(request.content))

                return httpx2.Response(200, json={"task_id": len(self.tasks)})

            case "PUT", ["tasks", task, "inputs", name]:
                self.inputs[int(task), name] = request.content

                return httpx2.Response(200)

            case "POST", ["tasks", task, "ready"]:
                self.ready.append(int(task))

                return httpx2.Response(200)

            case "GET", ["tasks", task, "outputs", name] if name in self.outputs:
                return httpx2.Response(200, content=self.outputs[name])

            case "GET", ["tasks", task]:
                return httpx2.Response(200, json={"task_id": int(task), "events": [], "nodes": []})

            case "GET", ["jobs", job]:
                return httpx2.Response(200, json=self.job(job))

            case "GET", ["history", _, "tasks", _, "log"]:
                return httpx2.Response(200, json={"start": 0, "end": 6, "first": 0, "text": LOG})

            case "GET", ["history"]:
                return httpx2.Response(200, json={"items": [], "query": dict(request.url.params)})

            case "POST", ["workflows"]:
                name = f"wf-{len(self.workflows) + 1}"
                self.workflows[name] = {"id": name, "status": "running", **json.loads(request.content)}

                return httpx2.Response(200, json={"id": name})

            case "GET", ["workflows"]:
                return httpx2.Response(200, json=list(self.workflows.values()))

            case "GET", ["workflows", name] if name in self.workflows:
                return httpx2.Response(200, json=self.workflows[name])

            case "POST", ["workflows", name, "cancel"] if name in self.workflows:
                self.workflows[name]["status"] = "cancelled"

                return httpx2.Response(200)

        return httpx2.Response(404, text="not found")

    def job(self, job_id: str) -> dict[str, Any]:
        tasks = [
            {"task_id": number, "status": self.status}
            for number, task in enumerate(self.tasks, 1)
            if task["job_id"] == job_id
        ]
        counts = dict.fromkeys(("staging", "pending", "running", "done", "failed"), 0)

        for task in tasks:
            counts[str(task["status"])] += 1

        return {"job_id": job_id, "total": len(tasks), **counts, "tasks": tasks}
