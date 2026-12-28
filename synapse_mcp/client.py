from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

import anyio
import httpx2

from synapse_mcp.config import KEY_PREFIX, is_loopback
from synapse_mcp.errors import ServerError, SynapseError
from synapse_mcp.types import Notes

ATTEMPTS = 4
MAX_FILE = 64 << 20


def _notes(answer: Mapping[str, Any]) -> Notes:
    notes: Notes = {}

    if answer.get("repeated"):
        notes["repeated"] = True

    if answer.get("storage_left_bytes") is not None:
        notes["storage_left_bytes"] = int(answer["storage_left_bytes"])

    return notes


def segment(value: str | int) -> str:
    text = str(value)

    if text in ("", ".", ".."):
        raise SynapseError(f"bad name {text!r}")

    return quote(text, safe="")


class Client:
    """The HTTP requests behind `Cluster`."""

    def __init__(
        self,
        url: str,
        token: str | None,
        transport: httpx2.AsyncBaseTransport | None = None,
        secrets: tuple[str, ...] = (),
    ) -> None:
        self.url = url
        self._token = token
        self._secrets = tuple(secret for secret in (token, *secrets) if secret)
        self._http = httpx2.AsyncClient(
            base_url=url,
            headers={"Authorization": f"Bearer {token}"} if token else {},
            timeout=httpx2.Timeout(60, connect=10),
            follow_redirects=False,
            trust_env=not is_loopback(httpx2.URL(url).host),
            transport=transport,
        )

    def application(self) -> str:
        """The key of the application that asks, or nothing for the owner."""
        return self._token if self._token and self._token.startswith(KEY_PREFIX) else ""

    async def aclose(self) -> None:
        await self._http.aclose()

    async def sign_in(self, email: str, password: str) -> str:
        return await self._open("/v1/sessions", {"email": email, "password": password}, "token")

    async def share_session(self, secret_sha256: str) -> str:
        """Offers a session to whoever holds the secret of this digest, and returns the code for it."""
        return await self._open("/v1/sessions/share", {"secret_sha256": secret_sha256}, "code")

    async def claim_session(self, code: str, secret: str) -> str:
        return await self._open("/v1/sessions/claim", {"code": code, "secret": secret}, "token")

    async def _open(self, path: str, body: dict[str, str], name: str) -> str:
        answer = await self._json("POST", path, json=body)

        try:
            return str(answer[name])

        except (KeyError, TypeError):
            raise SynapseError(f"{self.url} is not a Synapse server that opens sessions") from None

    async def sign_out(self) -> None:
        await self._request("POST", "/v1/sessions/end")

    async def drain(self, key: str) -> None:
        await self._request("POST", f"/v1/nodes/{segment(key)}/drain")

    async def resume(self, key: str) -> None:
        await self._request("POST", f"/v1/nodes/{segment(key)}/resume")

    async def revoke(self, key: str) -> None:
        await self._request("POST", f"/v1/nodes/{segment(key)}/revoke")

    async def install(self, key: str, tool: str) -> None:
        await self._request("POST", f"/v1/nodes/{segment(key)}/install", json={"tool": tool})

    async def info(self) -> dict[str, Any]:
        return dict(await self._json("GET", "/v1/cluster"))

    async def nodes(self) -> list[dict[str, Any]]:
        return list(await self._json("GET", "/v1/nodes"))

    async def upload_module(self, content: bytes) -> str:
        return str((await self._json("PUT", "/v1/modules", content=content))["sha"])

    async def missing_files(self, shas: list[str]) -> list[str]:
        return list(
            (await self._json("POST", "/v1/files/missing", json={"shas": shas}, repeat=True))["missing"]
        )

    async def upload_files(self, body: bytes) -> None:
        await self._request("PUT", "/v1/files", content=body, repeat=True)

    async def create_project(self, files: list[dict[str, Any]]) -> str:
        return str((await self._json("PUT", "/v1/projects", json={"files": files}, repeat=True))["project"])

    async def create_task(self, task: Mapping[str, Any]) -> tuple[int, Notes]:
        """The id of the task, and what the server said about the request."""
        answer = await self._json("POST", "/v1/tasks", json=task)

        return int(answer["task_id"]), _notes(answer)

    async def upload_input(self, task_id: int, name: str, content: bytes) -> None:
        await self._request("PUT", f"/v1/tasks/{task_id}/inputs/{segment(name)}", content=content)

    async def start_task(self, task_id: int) -> None:
        await self._request("POST", f"/v1/tasks/{task_id}/ready")

    async def task(self, task_id: int) -> dict[str, Any]:
        return dict(await self._json("GET", f"/v1/tasks/{task_id}"))

    async def task_log(self, job_id: str, task_id: int, params: Mapping[str, str | int]) -> dict[str, Any]:
        return dict(
            await self._json("GET", f"/v1/history/{segment(job_id)}/tasks/{task_id}/log", params=params)
        )

    async def output(self, task_id: int, name: str, limit: int = MAX_FILE) -> bytes:
        return await self._request("GET", f"/v1/tasks/{task_id}/outputs/{segment(name)}", limit=limit)

    async def job(self, job_id: str) -> dict[str, Any]:
        return dict(await self._json("GET", f"/v1/jobs/{segment(job_id)}"))

    async def job_history(self, job_id: str) -> dict[str, Any]:
        return dict(await self._json("GET", f"/v1/history/{segment(job_id)}"))

    async def cancel_job(self, job_id: str) -> None:
        await self._request("POST", f"/v1/jobs/{segment(job_id)}/cancel")

    async def free_job(self, job_id: str) -> int:
        return int((await self._json("DELETE", f"/v1/jobs/{segment(job_id)}/files"))["freed_bytes"])

    async def jobs(self, params: Mapping[str, str | int]) -> dict[str, Any]:
        return dict(await self._json("GET", "/v1/history", params=params))

    async def create_workflow(self, workflow: Mapping[str, Any]) -> tuple[str, Notes]:
        answer = await self._json("POST", "/v1/workflows", json=workflow)

        return str(answer["id"]), _notes(answer)

    async def translate_workflow(self, pipeline: Mapping[str, Any]) -> dict[str, Any]:
        return dict(await self._json("POST", "/v1/workflows/translate", json=pipeline, repeat=True))

    async def workflow(self, workflow_id: str) -> dict[str, Any]:
        return dict(await self._json("GET", f"/v1/workflows/{segment(workflow_id)}"))

    async def workflows(self) -> list[dict[str, Any]]:
        return list(await self._json("GET", "/v1/workflows"))

    async def cancel_workflow(self, workflow_id: str) -> None:
        await self._request("POST", f"/v1/workflows/{segment(workflow_id)}/cancel")

    async def free_workflow(self, workflow_id: str) -> int:
        answer = await self._json("DELETE", f"/v1/workflows/{segment(workflow_id)}/files")

        return int(answer["freed_bytes"])

    async def _json(self, method: str, path: str, **options: Any) -> Any:
        body = await self._request(method, path, **options)

        try:
            return httpx2.Response(200, content=body).json()

        except ValueError:
            raise SynapseError(f"{self.url} did not answer as a Synapse server") from None

    async def _request(
        self, method: str, path: str, *, limit: int = MAX_FILE, repeat: bool = False, **options: Any
    ) -> bytes:
        for attempt in range(1, ATTEMPTS + 1):
            try:
                status, body = await self._send(method, path, limit, options)

            except httpx2.HTTPError as error:
                if (repeat or method == "GET") and attempt < ATTEMPTS:
                    await anyio.sleep(attempt)
                    continue

                reason = self._clean(f"cannot reach {self.url}: {type(error).__name__}")

                raise ServerError(None, reason) from None

            if status == 503 and attempt < ATTEMPTS:
                await anyio.sleep(attempt)
                continue

            if 200 <= status < 300:
                return body

            raise ServerError(status, self._clean(self._reason(status, body)))

        raise ServerError(503, "the server is busy, try again")

    async def _send(self, method: str, path: str, limit: int, options: dict[str, Any]) -> tuple[int, bytes]:
        async with self._http.stream(method, path, **options) as response:
            body = bytearray()

            async for chunk in response.aiter_bytes():
                body += chunk

                if len(body) > limit:
                    raise SynapseError(f"the answer is larger than {limit} bytes")

            return response.status_code, bytes(body)

    def _reason(self, status: int, body: bytes) -> str:
        if 300 <= status < 400:
            return "redirects are not followed, check SYNAPSE_URL"

        reason = self._clean(body.decode("utf-8", "replace"))[:500].strip()

        if status == 401:
            return reason or "the token is wrong, was revoked or its session ended"

        return reason or "no reason given"

    def _clean(self, text: str) -> str:
        for secret in self._secrets:
            text = text.replace(secret, "[token]")

        return text
