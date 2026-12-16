"""Error and coverage guidance must match what actually happened on the wire."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
import respx
from mcp import Client
from mcp.types import TextResourceContents

from healthmark_mcp import server
from healthmark_mcp.client import HealthMarkClient
from tests.conftest import BASE_URL, TOKEN_URL

RESUBMIT = "Do not resubmit yet"
NO_TASK_SENT = "No request was submitted to HealthMark."


def _token_timeout(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("synthetic token timeout", request=request)


def _token_unreachable(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("synthetic token connect failure", request=request)


async def _call(name: str, arguments: dict[str, Any]) -> Any:
    async with Client(server.mcp) as client:
        return await client.call_tool(name, arguments)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("token_side_effect", "expected_code"),
    [
        (_token_timeout, "TIMEOUT: "),
        (_token_unreachable, "UPSTREAM_ERROR: "),
        (httpx.Response(429, headers={"Retry-After": "0"}, json={}), "RATE_LIMITED: "),
        (httpx.Response(503, headers={"Retry-After": "0"}, json={}), "UPSTREAM_ERROR: "),
    ],
    ids=["timeout", "connect-error", "http-429", "http-503"],
)
async def test_token_failure_during_a_read_never_warns_about_resubmission(
    configured_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    token_side_effect: Any,
    expected_code: str,
) -> None:
    if isinstance(token_side_effect, httpx.Response):
        token = respx_mock.post(TOKEN_URL).mock(return_value=token_side_effect)
    else:
        token = respx_mock.post(TOKEN_URL).mock(side_effect=token_side_effect)
    task = respx_mock.get(f"{BASE_URL}/roi/task/task-1")

    result = await _call("get_roi_request_status", {"task_id": "task-1"})

    assert result.is_error is True
    text = result.content[0].text
    assert text.startswith(expected_code), text
    assert RESUBMIT not in text
    assert NO_TASK_SENT in text
    assert "synthetic token" not in text
    assert token.called
    assert not task.called


@pytest.mark.asyncio
async def test_token_throttling_is_rate_limited_not_auth_failed(
    configured_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
) -> None:
    token = respx_mock.post(TOKEN_URL).mock(
        return_value=httpx.Response(429, headers={"Retry-After": "0"}, json={"error": "slow"})
    )

    result = await _call("get_roi_request", {"task_id": "task-1"})

    text = result.content[0].text
    assert text.startswith("RATE_LIMITED: ")
    assert "(HTTP 429)" in text
    assert "AUTH_FAILED" not in text
    # The token request is safe to resend, so throttling is retried before giving up.
    assert token.call_count == configured_client.settings.max_attempts


@pytest.mark.asyncio
async def test_rejected_credentials_stay_auth_failed(
    configured_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.post(TOKEN_URL).mock(
        return_value=httpx.Response(401, json={"error": "invalid_client"})
    )

    result = await _call("get_roi_request", {"task_id": "task-1"})

    assert result.content[0].text.startswith("AUTH_FAILED: HealthMark rejected the client")


@pytest.mark.asyncio
async def test_token_timeout_before_submission_sends_no_task_and_no_warning(
    configured_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    attorney_task: dict[str, Any],
) -> None:
    respx_mock.post(TOKEN_URL).mock(side_effect=_token_timeout)
    submit = respx_mock.post(f"{BASE_URL}/roi/task")

    result = await _call(
        "create_attorney_roi_request",
        {"task": attorney_task, "request_profile": "API_Attorney", "confirm": True},
    )

    text = result.content[0].text
    assert text.startswith("TIMEOUT: ")
    assert RESUBMIT not in text
    assert NO_TASK_SENT in text
    assert not submit.called


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "expected_code"),
    [
        (httpx.ReadTimeout, "TIMEOUT: "),
        (httpx.ConnectError, "UPSTREAM_ERROR: "),
    ],
    ids=["timeout", "connect-error"],
)
async def test_task_post_transport_failure_still_warns_about_resubmission(
    configured_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
    attorney_task: dict[str, Any],
    failure: type[httpx.TransportError],
    expected_code: str,
) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise failure("synthetic task failure", request=request)

    submit = respx_mock.post(f"{BASE_URL}/roi/task").mock(side_effect=fail)

    result = await _call(
        "create_attorney_roi_request",
        {"task": attorney_task, "request_profile": "API_Attorney", "confirm": True},
    )

    text = result.content[0].text
    assert text.startswith(expected_code)
    assert RESUBMIT in text
    assert "experimental_list_roi_requests" in text
    assert submit.call_count == 1


@pytest.mark.asyncio
async def test_read_timeout_after_token_does_not_warn_about_resubmission(
    configured_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("synthetic read timeout", request=request)

    respx_mock.get(f"{BASE_URL}/roi/task/task-1").mock(side_effect=fail)

    result = await _call("get_roi_request_status", {"task_id": "task-1"})

    text = result.content[0].text
    assert text.startswith("TIMEOUT: ")
    assert RESUBMIT not in text


@pytest.mark.asyncio
async def test_capped_results_reserve_filter_advice_for_record_sources(
    configured_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
) -> None:
    """At 100 of 101 results, only the tool with filters may be told to narrow them."""
    entries = [{"resource": {"resourceType": "Organization", "id": f"org-{n}"}} for n in range(101)]
    respx_mock.get(f"{BASE_URL}/roi/organization").mock(
        return_value=httpx.Response(
            200, json={"resourceType": "Bundle", "total": 101, "entry": entries}
        )
    )

    async with Client(server.mcp) as client:
        payers = await client.call_tool("search_payers", {"limit": 100})
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        resource = await client.read_resource("healthmark://capabilities")
    assert isinstance(resource.contents[0], TextResourceContents)
    capabilities = json.loads(resource.contents[0].text)

    assert payers.structured_content["pagination"]["has_more"] is True
    assert payers.structured_content["pagination"]["returned"] == 100

    filters = set(tools["search_record_sources"].input_schema["properties"]) - {"limit"}
    assert filters, "search_record_sources must keep its filters"
    for name in ("search_payers", "experimental_list_roi_requests"):
        assert set(tools[name].input_schema["properties"]) == {"limit"}
        continuation = capabilities["tools"][name]["pagination"]["continuation"]
        assert "narrow" not in continuation.lower(), name
        assert "cannot be reached" in continuation, name
        assert "100" in continuation, name
    record_sources = capabilities["tools"]["search_record_sources"]["pagination"]
    assert "Narrow the filters" in record_sources["continuation"]


def test_served_guidance_does_not_tell_limit_only_tools_to_narrow_filters() -> None:
    discovery = server.INSTRUCTIONS.split("\n\n")[1]
    assert "narrow its filters" in discovery
    assert "search_payers and experimental_list_roi_requests take only limit" in discovery

    sections = {
        heading: body
        for heading, _, body in (
            block.partition("\n") for block in server.WORKFLOWS_GUIDE.split("\n## ")[1:]
        )
    }
    for heading in ("Find a payer", "Review requests"):
        assert "narrow" not in sections[heading].lower(), heading
        assert "cannot be reached" in sections[heading], heading


@pytest.mark.asyncio
async def test_schema_rejection_bypasses_coded_errors_as_documented(
    configured_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
) -> None:
    """README: arguments failing the input schema get the SDK's message, not a code."""
    token = respx_mock.post(TOKEN_URL)
    vendor = respx_mock.route(url__startswith=BASE_URL)

    missing = await _call("get_roi_request", {})
    too_big = await _call("search_payers", {"limit": 500})

    for result in (missing, too_big):
        assert result.is_error is True
        assert result.content[0].text.startswith("Error executing tool ")
        assert "validation error" in result.content[0].text
    assert "task_id" in missing.content[0].text
    assert not token.called
    assert not vendor.called
