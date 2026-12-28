import json
import logging
from typing import Any

import httpx2
import pytest
import sentry_sdk
from sentry_sdk.transport import Transport
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from synapse_mcp import telemetry

DSN = "https://public@example.invalid/1"
SECRET = "syn_key_very-secret"


class Recorder(Transport):
    def __init__(self) -> None:
        super().__init__()
        self.sent: list[str] = []

    def capture_envelope(self, envelope: Any) -> None:
        self.sent.append(envelope.serialize().decode())


def test_off_without_a_dsn() -> None:
    assert telemetry.init({}) is False
    assert telemetry.init({"SENTRY_DSN": "  "}) is False


def test_an_error_carries_no_message_and_no_variables() -> None:
    assert telemetry.init({"SENTRY_DSN": DSN})

    recorder = Recorder()
    sentry_sdk.get_client().transport = recorder

    try:
        command = f"cat /home/someone/private.txt {SECRET}"

        try:
            raise ValueError(command)
        except ValueError:
            logging.getLogger("synapse_mcp.tests").exception("failed: %s", command)

        logging.getLogger("synapse_mcp.tests").error("no exception, %s", command)
        sentry_sdk.flush()

    finally:
        sentry_sdk.init()

    sent = "".join(recorder.sent)

    assert "ValueError" in sent
    assert sent.count('"type":"event"') == 1

    for private in (SECRET, "private.txt", "someone", "failed", "vars", "context_line"):
        assert private not in sent


@pytest.mark.anyio
async def test_a_span_carries_only_the_method_and_the_route(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(telemetry, "TRACES_SAMPLE_RATE", 1.0)
    assert telemetry.init({"SENTRY_DSN": DSN}, traces=True)

    recorder = Recorder()
    sentry_sdk.get_client().transport = recorder

    async def answer(_: Any) -> PlainTextResponse:
        return PlainTextResponse("ok")

    app = telemetry.Traced(Starlette(routes=[Route("/{path:path}", answer)]))

    try:
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url="http://test") as client:
            await client.get(f"/{SECRET}?code={SECRET}", headers={"authorization": SECRET})

        sentry_sdk.flush()

    finally:
        sentry_sdk.init()

    sent = "".join(recorder.sent)

    assert "GET other" in sent
    assert SECRET not in sent
    assert json.dumps("server.address") not in sent


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
