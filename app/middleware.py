"""Per-request context: request ID, access log, and a last-resort 500 handler.

Written as plain ASGI middleware (not BaseHTTPMiddleware) so the request runs in the same task and
context variables flow naturally into the endpoint.
"""
from __future__ import annotations

import json
import logging
import re
import time
import uuid

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.errors import PROBLEM_MEDIA_TYPE, problem_body
from app.logging import request_id_var, tenant_var

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
access_logger = logging.getLogger("app.access")
logger = logging.getLogger(__name__)


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _incoming_request_id(scope) or uuid.uuid4().hex
        request_token, tenant_token = request_id_var.set(request_id), tenant_var.set(None)
        started = time.perf_counter()
        status = 500
        response_started = False

        async def send_with_request_id(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                status, response_started = message["status"], True
                MutableHeaders(scope=message).append("X-Request-ID", request_id)
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception:
            # Anything not turned into a problem response by the app's handlers ends here.
            logger.exception("unhandled error")
            if not response_started:
                await _send_internal_error(send_with_request_id)
        finally:
            access_logger.info(
                "request",
                extra={
                    "method": scope["method"],
                    "path": scope["path"],
                    "status": status,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                    "tenant": _state_tenant(scope),
                },
            )
            request_id_var.reset(request_token)
            tenant_var.reset(tenant_token)


def _incoming_request_id(scope: Scope) -> str | None:
    for name, value in scope.get("headers", []):
        if name == b"x-request-id":
            candidate = value.decode("latin-1")
            return candidate if _REQUEST_ID_RE.match(candidate) else None
    return None


def _state_tenant(scope: Scope) -> str | None:
    state = scope.get("state")
    if isinstance(state, dict):
        return state.get("tenant")
    return getattr(state, "tenant", None)


async def _send_internal_error(send: Send) -> None:
    body = json.dumps(problem_body(500, "internal_error", "Internal error",
                                   "Unexpected error. Quote the request ID when reporting it.")).encode()
    await send({"type": "http.response.start", "status": 500,
                "headers": [(b"content-type", PROBLEM_MEDIA_TYPE.encode()),
                            (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})
