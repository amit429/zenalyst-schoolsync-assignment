"""Errors as RFC 9457 problem details (application/problem+json).

Code raises a ProblemError subclass; the handlers installed here turn it, FastAPI's validation
errors, routing errors and any unexpected exception into the same JSON shape. Stack traces are
logged, never returned.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

PROBLEM_TYPE_BASE = "https://schoolsync.example/problems/"
PROBLEM_MEDIA_TYPE = "application/problem+json"

logger = logging.getLogger(__name__)


class ProblemError(Exception):
    status: int = 500
    code: str = "internal_error"
    title: str = "Internal error"

    def __init__(self, detail: str, *, code: str | None = None, title: str | None = None,
                 extra: dict[str, Any] | None = None):
        super().__init__(detail)
        self.detail = detail
        if code is not None:
            self.code = code
        if title is not None:
            self.title = title
        self.extra = extra or {}

    def to_body(self) -> dict[str, Any]:
        return problem_body(self.status, self.code, self.title, self.detail, self.extra)


class Unauthorized(ProblemError):
    status, code, title = 401, "unauthorized", "Missing or invalid API key"


class NotFound(ProblemError):
    status, code, title = 404, "not_found", "Not found"


class Unprocessable(ProblemError):
    status, code, title = 422, "invalid_request", "Invalid request"


class Conflict(ProblemError):
    status, code, title = 409, "conflict", "Conflict"


class NotBuilt(Conflict):
    code, title = "not_built", "Not built"


class ServiceUnavailable(ProblemError):
    status, code, title = 503, "service_unavailable", "Service unavailable"


def problem_body(status: int, code: str, title: str, detail: str,
                 extra: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"type": PROBLEM_TYPE_BASE + code, "title": title, "status": status, "detail": detail, **(extra or {})}


def problem_response(status: int, code: str, title: str, detail: str,
                     extra: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(problem_body(status, code, title, detail, extra), status_code=status,
                        media_type=PROBLEM_MEDIA_TYPE, headers=headers)


async def _handle_problem(request: Request, exc: ProblemError) -> JSONResponse:
    return problem_response(exc.status, exc.code, exc.title, exc.detail, exc.extra)


async def _handle_http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    if exc.status_code == 404:
        code, title, detail = "not_found", "Not found", "No such resource."
    elif exc.status_code == 405:
        code, title, detail = "method_not_allowed", "Method not allowed", f"{request.method} is not allowed here."
    else:
        code, title, detail = "http_error", "HTTP error", str(exc.detail)
    return problem_response(exc.status_code, code, title, detail, headers=getattr(exc, "headers", None))


async def _handle_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Only the location and message of each error: never echo the submitted values back.
    errors = [{"loc": [str(part) for part in err.get("loc", ())], "msg": err.get("msg", "")}
              for err in exc.errors()]
    detail = "; ".join(f"{'.'.join(e['loc'])}: {e['msg']}" for e in errors) or "The request is not valid."
    return problem_response(422, "invalid_request", "Invalid request", detail, {"errors": errors})


async def _handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled error")
    return problem_response(500, "internal_error", "Internal error",
                            "Unexpected error. Quote the request ID when reporting it.")


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ProblemError, _handle_problem)
    app.add_exception_handler(StarletteHTTPException, _handle_http)
    app.add_exception_handler(RequestValidationError, _handle_validation)
    app.add_exception_handler(Exception, _handle_unexpected)
