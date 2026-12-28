import logging
from collections.abc import Mapping
from pathlib import PurePath
from typing import Any

import sentry_sdk
from sentry_sdk.integrations import Integration
from sentry_sdk.integrations.atexit import AtexitIntegration
from sentry_sdk.integrations.dedupe import DedupeIntegration
from sentry_sdk.integrations.excepthook import ExcepthookIntegration
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.integrations.threading import ThreadingIntegration
from starlette.types import ASGIApp, Receive, Scope, Send

from synapse_mcp import __version__

TRACES_SAMPLE_RATE = 0.1
METHODS = ("GET", "POST", "DELETE", "OPTIONS", "HEAD")
ROUTES = (
    "/",
    "/mcp",
    "/authorize",
    "/connected",
    "/token",
    "/revoke",
    "/.well-known/oauth-authorization-server",
    "/.well-known/oauth-protected-resource/mcp",
)
EVENT_KEYS = ("event_id", "timestamp", "platform", "level", "release", "environment", "server_name", "sdk")
FRAME_KEYS = ("module", "function", "lineno", "in_app")
SPAN_ATTRIBUTES = (
    "sentry.release",
    "sentry.environment",
    "sentry.sdk.name",
    "sentry.sdk.version",
    "sentry.segment.id",
    "sentry.segment.name",
    "sentry.origin",
    "sentry.op",
)


def init(env: Mapping[str, str], traces: bool = False) -> bool:
    """Reports errors to the project of SENTRY_DSN. Without it, nothing is sent."""
    dsn = env.get("SENTRY_DSN", "").strip()

    if not dsn:
        return False

    integrations: list[Integration] = [
        AtexitIntegration(),
        DedupeIntegration(),
        ExcepthookIntegration(),
        LoggingIntegration(level=None, event_level=logging.ERROR),
        ThreadingIntegration(),
    ]

    sentry_sdk.init(
        dsn=dsn,
        release=f"synapsecloud-mcp@{__version__}",
        server_name="synapse-mcp",
        default_integrations=False,
        auto_enabling_integrations=False,
        integrations=integrations,
        data_collection={
            "user_info": False,
            "http_bodies": [],
            "stack_frame_variables": False,
            "frame_context_lines": 0,
        },
        max_breadcrumbs=0,
        send_client_reports=False,
        trace_propagation_targets=[],
        traces_sample_rate=TRACES_SAMPLE_RATE if traces else None,
        before_send=scrub,
        before_send_span=scrub_span,
    )

    return True


def scrub(event: Any, _: Any) -> Any:
    """Keeps the type of each exception and the place in the code, and nothing that came from a request."""
    values = event.get("exception", {}).get("values")

    if not values:
        return None

    kept = {key: event[key] for key in EVENT_KEYS if key in event}
    kept["exception"] = {"values": [_exception(value) for value in values]}

    return kept


def scrub_span(span: Any, _: Any) -> Any:
    attributes = span.get("attributes") or {}
    span["attributes"] = {key: value for key, value in attributes.items() if key in SPAN_ATTRIBUTES}

    return span


def _exception(value: Mapping[str, Any]) -> dict[str, Any]:
    kept = {key: value[key] for key in ("type", "module", "mechanism") if key in value}

    if "mechanism" in kept:
        kept["mechanism"] = {
            key: kept["mechanism"][key]
            for key in ("type", "handled", "exception_id", "parent_id")
            if key in kept["mechanism"]
        }

    frames = (value.get("stacktrace") or {}).get("frames") or []
    kept["stacktrace"] = {"frames": [_frame(frame) for frame in frames]}

    return kept


def _frame(frame: Mapping[str, Any]) -> dict[str, Any]:
    kept = {key: frame[key] for key in FRAME_KEYS if key in frame}
    filename = frame.get("filename")

    if filename:
        kept["filename"] = PurePath(filename).name if PurePath(filename).is_absolute() else filename

    return kept


class Traced:
    """One sampled span for each request, named by its method and its route."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)

            return

        method = scope["method"] if scope["method"] in METHODS else "OTHER"
        route = scope["path"] if scope["path"] in ROUTES else "other"

        with sentry_sdk.traces.start_span(
            f"{method} {route}", {"sentry.op": "http.server"}, parent_span=None
        ):
            await self._app(scope, receive, send)
