from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

import anyio
import httpx2

from synapse_mcp.config import is_loopback
from synapse_mcp.errors import ServerError, SynapseError

ATTEMPTS = 4
MAX_FILE = 64 << 20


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
        self._secrets = tuple(secret for secret in (token, *secrets) if secret)
        self._http = httpx2.AsyncClient(
            base_url=url,
            headers={"Authorization": f"Bearer {token}"} if token else {},
            timeout=httpx2.Timeout(60, connect=10),
            follow_redirects=False,
            trust_env=not is_loopback(httpx2.URL(url).host),
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    def redact(self, *secrets: str) -> None:
        """Keep these out of the text of every error."""
        self._secrets += tuple(secret for secret in secrets if secret)

    async def sign_in(self, email: str, password: str, visitor: str = "") -> str:
        """`visitor` is the address of the person, for the limits of the server on sign in attempts."""
        body = {"email": email, "password": password}
        headers = {"X-Synapse-Visitor": visitor} if visitor else {}
        answer = await self._json("POST", "/v1/sessions", json=body, headers=headers)

        try:
            return str(answer["token"])

        except (KeyError, TypeError):
            raise SynapseError(f"{self.url} did not answer as a Synapse server") from None

    async def sign_out(self) -> None:
        await self._request("POST", "/v1/sessions/end")

    async def change_password(self, current: str, password: str) -> None:
        await self._request("POST", "/v1/password", json={"current": current, "password": password})

    async def forgot_password(self, email: str) -> None:
        await self._request("POST", "/v1/password/forgot", json={"email": email})

    async def reset_password(self, token: str, password: str) -> None:
        await self._request("POST", "/v1/password/reset", json={"token": token, "password": password})

    async def drain(self, key: str) -> None:
        await self._request("POST", f"/v1/nodes/{segment(key)}/drain")

    async def resume(self, key: str) -> None:
        await self._request("POST", f"/v1/nodes/{segment(key)}/resume")

    async def revoke(self, key: str) -> None:
        await self._request("POST", f"/v1/nodes/{segment(key)}/revoke")

    async def info(self) -> dict[str, Any]:
        return dict(await self._json("GET", "/v1/cluster"))

    async def nodes(self) -> list[dict[str, Any]]:
        return list(await self._json("GET", "/v1/nodes"))

    async def upload_module(self, content: bytes) -> str:
        return str((await self._json("PUT", "/v1/modules", content=content))["sha"])

    async def create_task(self, task: Mapping[str, Any]) -> int:
        return int((await self._json("POST", "/v1/tasks", json=task))["task_id"])

    async def upload_input(self, task_id: int, name: str, content: bytes) -> None:
        await self._request("PUT", f"/v1/tasks/{task_id}/inputs/{segment(name)}", content=content)

    async def start_task(self, task_id: int) -> None:
        await self._request("POST", f"/v1/tasks/{task_id}/ready")

    async def task(self, task_id: int) -> dict[str, Any]:
        return dict(await self._json("GET", f"/v1/tasks/{task_id}"))

    async def task_log(self, job_id: str, task_id: int, size: int, before: int | None) -> dict[str, Any]:
        params = {"bytes": size} if before is None else {"bytes": size, "before": before}

        return dict(
            await self._json("GET", f"/v1/history/{segment(job_id)}/tasks/{task_id}/log", params=params)
        )

    async def output(self, task_id: int, name: str, limit: int = MAX_FILE) -> bytes:
        return await self._request("GET", f"/v1/tasks/{task_id}/outputs/{segment(name)}", limit=limit)

    async def job(self, job_id: str) -> dict[str, Any]:
        return dict(await self._json("GET", f"/v1/jobs/{segment(job_id)}"))

    async def jobs(self, params: Mapping[str, str | int]) -> dict[str, Any]:
        return dict(await self._json("GET", "/v1/history", params=params))

    async def create_workflow(self, stages: list[dict[str, Any]]) -> str:
        return str((await self._json("POST", "/v1/workflows", json={"stages": stages}))["id"])

    async def workflow(self, workflow_id: str) -> dict[str, Any]:
        return dict(await self._json("GET", f"/v1/workflows/{segment(workflow_id)}"))

    async def workflows(self) -> list[dict[str, Any]]:
        return list(await self._json("GET", "/v1/workflows"))

    async def cancel_workflow(self, workflow_id: str) -> None:
        await self._request("POST", f"/v1/workflows/{segment(workflow_id)}/cancel")

    async def _json(self, method: str, path: str, **options: Any) -> Any:
        body = await self._request(method, path, **options)

        try:
            return httpx2.Response(200, content=body).json()

        except ValueError:
            raise SynapseError(f"{self.url} did not answer as a Synapse server") from None

    async def _request(self, method: str, path: str, *, limit: int = MAX_FILE, **options: Any) -> bytes:
        for attempt in range(1, ATTEMPTS + 1):
            try:
                status, body = await self._send(method, path, limit, options)

            except httpx2.HTTPError as error:
                if method == "GET" and attempt < ATTEMPTS:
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
