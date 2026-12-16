"""Redacted, actionable tool errors for the HealthMark Exchange MCP server.

Every anticipated failure becomes ``CODE: reason. Next step.`` HealthMark's
error text, request URLs, headers and tokens never reach the MCP client or the
server log through this path.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Awaitable, Callable
from typing import Any, ParamSpec, TypeVar

import httpx
from mcp.types import CallToolResult, TextContent

from healthmark_mcp.client import HealthMarkAPIError

ERROR_CODES = (
    "AUTH_FAILED",
    "PERMISSION_DENIED",
    "NOT_FOUND",
    "VALIDATION_ERROR",
    "RATE_LIMITED",
    "UPSTREAM_ERROR",
    "TIMEOUT",
    "UNSUPPORTED",
)

# A submission that fails after it was sent may still have been created. Only a Task POST
# can create a request, so only a Task POST failure carries this warning.
_RESUBMIT = (
    "Do not resubmit yet. The request may have been created, so check "
    "experimental_list_roi_requests first."
)
_TASK_ROUTE = "/roi/task"
_NO_TASK_SENT = "No request was submitted to HealthMark."
_SAFE_TOKEN = re.compile(r"[A-Za-z0-9._-]{1,64}")

_P = ParamSpec("_P")
_R = TypeVar("_R")


class ToolFailure(Exception):
    """An anticipated failure with a public code, reason and next step."""

    def __init__(self, code: str, reason: str, next_step: str) -> None:
        if code not in ERROR_CODES:
            raise ValueError(f"unknown error code {code!r}")
        super().__init__(f"{code}: {reason}. {next_step}")
        self.code = code


def safe_token(value: Any, fallback: str) -> str:
    """Return a short identifier or status for a message, or the fallback."""
    return value if isinstance(value, str) and _SAFE_TOKEN.fullmatch(value) else fallback


def _api_failure(exc: HealthMarkAPIError) -> ToolFailure:
    status = exc.status_code
    where = f" (HTTP {status})" if status is not None else ""
    if exc.token_request:
        # The token request runs before any Task is sent, so it never warns about resubmission.
        if exc.timed_out:
            return ToolFailure(
                "TIMEOUT",
                "HealthMark did not issue an access token in time",
                f"Retry later. {_NO_TASK_SENT}",
            )
        if status == 429:
            return ToolFailure(
                "RATE_LIMITED",
                f"HealthMark is limiting access-token requests and the retries ran out{where}",
                f"Wait a minute, then retry. {_NO_TASK_SENT}",
            )
        if status is not None and 400 <= status < 500:
            return ToolFailure(
                "AUTH_FAILED",
                f"HealthMark rejected the client credentials{where}",
                "Check HEALTHMARK_CLIENT_ID, HEALTHMARK_CLIENT_SECRET and "
                "HEALTHMARK_TOKEN_AUTH_METHOD, then restart the server.",
            )
        return ToolFailure(
            "UPSTREAM_ERROR",
            f"HealthMark did not issue a usable access token{where}",
            "Retry later. If it persists, confirm the token URL with HealthMark support. "
            f"{_NO_TASK_SENT}",
        )
    if status == 401:
        return ToolFailure(
            "AUTH_FAILED",
            f"HealthMark rejected the access token{where}",
            "Check the client credentials and scopes with HealthMark support, then restart "
            "the server.",
        )
    if status == 403:
        return ToolFailure(
            "PERMISSION_DENIED",
            f"The HealthMark client cannot access that record or route{where}",
            "Ask HealthMark support to confirm the system scopes and CORE or AUDIT provisioning.",
        )
    if status == 404:
        return ToolFailure(
            "NOT_FOUND",
            f"HealthMark has no record for that identifier{where}",
            "Check the task id or search filters and retry.",
        )
    if status in (400, 409, 422):
        return ToolFailure(
            "VALIDATION_ERROR",
            f"HealthMark rejected the request values{where}",
            "Check the arguments or the Task against HealthMark's template and retry.",
        )
    # Past the token branch, method is set by request_json, whose only POST is the Task POST.
    if status == 429:
        next_step = _RESUBMIT if exc.method == "POST" else "Wait a minute, then retry."
        return ToolFailure(
            "RATE_LIMITED",
            f"HealthMark is limiting requests and the retries ran out{where}",
            next_step,
        )
    if status in (405, 501):
        return ToolFailure(
            "UNSUPPORTED",
            f"HealthMark does not support this request for the account{where}",
            "Use another listed tool for the task, or ask HealthMark support about access.",
        )
    next_step = (
        _RESUBMIT
        if exc.method == "POST"
        else "Retry later. If it persists, check the HealthMark service status."
    )
    return ToolFailure(
        "UPSTREAM_ERROR",
        f"HealthMark returned an error or an unexpected response{where}",
        next_step,
    )


def _sent_task_post(exc: httpx.HTTPError) -> bool:
    """True only for a POST to the Task route, the one request that can create a request."""
    try:
        request = exc.request
    except RuntimeError:
        return False
    return request.method.upper() == "POST" and request.url.path.rstrip("/").endswith(_TASK_ROUTE)


def public_message(exc: BaseException) -> str:
    """Return the client-safe message for an anticipated failure."""
    if isinstance(exc, ToolFailure):
        return str(exc)
    if isinstance(exc, HealthMarkAPIError):
        return str(_api_failure(exc))
    if isinstance(exc, httpx.TimeoutException):
        next_step = _RESUBMIT if _sent_task_post(exc) else "Retry later."
        return str(ToolFailure("TIMEOUT", "HealthMark did not answer in time", next_step))
    if isinstance(exc, httpx.HTTPError):
        next_step = (
            _RESUBMIT if _sent_task_post(exc) else "Check the server's network access and retry."
        )
        return str(ToolFailure("UPSTREAM_ERROR", "HealthMark could not be reached", next_step))
    detail = " ".join(str(exc).split())[:300] or "invalid input"
    return str(
        ToolFailure(
            "VALIDATION_ERROR",
            "The request failed a local check and was not sent",
            f"Fix the input and retry ({detail}).",
        )
    )


def public_errors(
    fn: Callable[_P, Awaitable[_R]],
) -> Callable[_P, Awaitable[_R | CallToolResult]]:
    """Return anticipated failures as redacted MCP error results. Cancellation passes through.

    The MCP SDK validates arguments against the input schema before this wrapper runs, so a
    missing required argument or an out-of-range value returns the SDK's own validation
    error, not a coded message.
    """

    @functools.wraps(fn)
    async def wrapped(*args: _P.args, **kwargs: _P.kwargs) -> _R | CallToolResult:
        try:
            return await fn(*args, **kwargs)
        except (ToolFailure, HealthMarkAPIError, httpx.HTTPError, ValueError) as exc:
            return CallToolResult(
                content=[TextContent(type="text", text=public_message(exc))],
                is_error=True,
            )

    return wrapped
