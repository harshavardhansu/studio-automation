"""Every API error is an RFC 9457 Problem Details response.

Unexpected failures never leak internal messages. They carry an ``errorId`` that is also written
to the server log, so an operator can match a user's report with the failure.
"""

import logging
import uuid
from http import HTTPStatus
from typing import Any

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from opentelemetry import trace
from pydantic.alias_generators import to_camel
from starlette.exceptions import HTTPException

log = logging.getLogger(__name__)


class ApiError(Exception):
    """An expected, client-facing failure. Its detail is safe to show to the caller."""

    def __init__(self, status: int, kind: str, title: str, detail: str, **properties: Any) -> None:
        super().__init__(detail)
        self.status = status
        self.kind = kind
        self.title = title
        self.detail = detail
        self.properties = properties


def not_found(resource: str) -> ApiError:
    return ApiError(404, "not-found", "Not found", f"{resource} was not found.")


def conflict(detail: str) -> ApiError:
    return ApiError(409, "conflict", "Conflict", detail)


def stale_version(resource: str) -> ApiError:
    return ApiError(409, "stale-version", "Stale version",
                    f"{resource} was changed by someone else. Reload it and try again.")


def forbidden(detail: str) -> ApiError:
    return ApiError(403, "forbidden", "Forbidden", detail)


def bad_request(detail: str) -> ApiError:
    return ApiError(400, "bad-request", "Bad request", detail)


def problem(status: int, kind: str | None, title: str, detail: str | None = None,
            headers: dict[str, str] | None = None, **properties: Any) -> JSONResponse:
    body: dict[str, Any] = {"type": f"urn:studio-automation:problem:{kind}" if kind else "about:blank",
                            "title": title, "status": status}
    if detail is not None:
        body["detail"] = detail
    return JSONResponse({**body, **properties}, status, headers, "application/problem+json")


def _field(location: tuple[int | str, ...]) -> str:
    name = ""
    for part in location:
        name += f"[{part}]" if isinstance(part, int) else f".{part}" if name else part
    return name


def _message(error: Any) -> str:
    context = error.get("ctx", {})
    match error["type"]:
        case "missing":
            return "must not be null"
        case "string_too_long" | "too_long":
            return f"size must be between 0 and {context['max_length']}"
        case "string_pattern_mismatch":
            return f'must match "{context["pattern"]}"'
        case "value_error":
            return str(error["msg"]).removeprefix("Value error, ")
        case _:
            return "must not be null" if error.get("input") is None else str(error["msg"])


async def _validation(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    errors = exc.errors()
    for error in errors:
        if error["loc"][0] != "body":
            return problem(400, "bad-request", "Bad request",
                           f"Parameter '{to_camel(str(error['loc'][-1]))}' has an invalid value.")
        if error["type"] == "json_invalid":
            return problem(400, None, "Bad Request", "Failed to read request")
    return problem(400, "validation", "Invalid request", "Request validation failed.",
                   errors=[{"field": _field(e["loc"][1:]), "message": _message(e)} for e in errors])


async def _api_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ApiError)
    return problem(exc.status, exc.kind, exc.title, exc.detail, **exc.properties)


async def _http(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, HTTPException)
    return problem(exc.status_code, None, HTTPStatus(exc.status_code).phrase, headers=dict(exc.headers or {}))


async def _duplicate(_: Request, exc: Exception) -> JSONResponse:
    return problem(409, "duplicate", "Duplicate", "A record with the same name or key already exists.")


async def _integrity(_: Request, exc: Exception) -> JSONResponse:
    log.info("Rejected request violating a data constraint: %s", exc)
    return problem(400, "integrity", "Invalid reference",
                   "The request refers to data that does not exist or violates a data rule.")


async def _unexpected(_: Request, exc: Exception) -> JSONResponse:
    # With tracing on, the id also finds the trace. Otherwise it finds the entry in the log.
    context = trace.get_current_span().get_span_context()
    error_id = trace.format_trace_id(context.trace_id) if context.is_valid else str(uuid.uuid4())
    log.error("Unhandled exception [errorId=%s]", error_id, exc_info=exc)
    return problem(500, "internal", "Internal error",
                   "An unexpected error occurred. Quote the errorId when reporting it.", errorId=error_id)


# For the description of the API. FastAPI would announce its own form of validation errors with status 422 instead.
REFUSED: dict[int | str, dict[str, Any]] = {"4XX": {
    "description": "Refused. The answer says why.",
    "content": {"application/problem+json": {"schema": {"$ref": "#/components/schemas/Refusal"}}}}}
_REFUSAL = {
    "title": "Refusal", "type": "object", "required": ["type", "title", "status"],
    "description": "RFC 9457. Some kinds of problems have more properties.",
    "properties": {
        "type": {"type": "string", "description": "The kind, such as urn:studio-automation:problem:validation"},
        "title": {"type": "string"}, "status": {"type": "integer"}, "detail": {"type": "string"},
        "errors": {"type": "array", "description": "What is wrong with which field of the request",
                   "items": {"type": "object", "required": ["field", "message"], "properties": {
                       "field": {"type": "string"}, "message": {"type": "string"}}}}}}


def install(app: FastAPI) -> None:
    describe = app.openapi

    def with_problems() -> dict[str, Any]:
        description = describe()
        assert description["components"]["schemas"].setdefault("Refusal", _REFUSAL) is _REFUSAL, "the name is taken"
        return description

    app.openapi = with_problems  # type: ignore[method-assign]
    app.add_exception_handler(RequestValidationError, _validation)
    app.add_exception_handler(ApiError, _api_error)
    app.add_exception_handler(HTTPException, _http)
    app.add_exception_handler(psycopg.errors.UniqueViolation, _duplicate)
    app.add_exception_handler(psycopg.IntegrityError, _integrity)
    app.add_exception_handler(psycopg.DataError, _integrity)
    app.add_exception_handler(Exception, _unexpected)
