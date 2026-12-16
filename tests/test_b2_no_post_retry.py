"""A POST that submits a request is sent once: a retry after a 5xx could submit it twice."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
import respx
from mcp import Client
from mcp.types import TextContent

from healthmark_mcp import server
from healthmark_mcp.client import HealthMarkAPIError, HealthMarkClient
from tests.conftest import BASE_URL, TOKEN_URL


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [500, 503, 429])
async def test_post_task_is_sent_once_on_retryable_status(
    api_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
    attorney_task: dict[str, Any],
    status: int,
) -> None:
    route = respx_mock.post(f"{BASE_URL}/roi/task").mock(
        return_value=httpx.Response(
            status, headers={"Retry-After": "0"}, json={"message": "Vendor failed"}
        )
    )

    with pytest.raises(HealthMarkAPIError, match="Vendor failed") as exc_info:
        await api_client.post_task(attorney_task)

    assert route.call_count == 1
    assert exc_info.value.status_code == status


@pytest.mark.asyncio
async def test_get_still_retries_5xx_then_succeeds(
    api_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
) -> None:
    route = respx_mock.get(f"{BASE_URL}/roi/task/task-1").mock(
        side_effect=[
            httpx.Response(503, json={"message": "Temporarily unavailable"}),
            httpx.Response(200, json={"resourceType": "Task", "id": "task-1"}),
        ]
    )

    task = await api_client.get_task("task-1")

    assert task["id"] == "task-1"
    assert route.call_count == 2


@pytest.mark.asyncio
async def test_token_request_post_is_still_retried_after_5xx(
    api_client: HealthMarkClient, respx_mock: respx.MockRouter
) -> None:
    token = respx_mock.post(TOKEN_URL).mock(
        side_effect=[
            httpx.Response(502, json={"message": "Bad gateway"}),
            httpx.Response(
                200,
                json={"access_token": "mock-token", "token_type": "Bearer", "expires_in": 60},
            ),
        ]
    )
    respx_mock.get(f"{BASE_URL}/roi/task/task-1").mock(
        return_value=httpx.Response(200, json={"resourceType": "Task", "id": "task-1"})
    )

    task = await api_client.get_task("task-1")

    assert task["id"] == "task-1"
    assert token.call_count == 2


@pytest.mark.asyncio
async def test_create_tool_sends_one_post_and_surfaces_the_error(
    configured_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
    attorney_task: dict[str, Any],
) -> None:
    route = respx_mock.post(f"{BASE_URL}/roi/task").mock(
        return_value=httpx.Response(503, json={"message": "Temporarily unavailable"})
    )

    async with Client(server.mcp) as client:
        result = await client.call_tool(
            "create_attorney_roi_request",
            {"task": attorney_task, "request_profile": "API_Attorney", "confirm": True},
        )

    assert result.is_error is True
    assert isinstance(result.content[0], TextContent)
    text = result.content[0].text
    assert text.startswith("UPSTREAM_ERROR: ")
    assert "Do not resubmit yet" in text
    assert "experimental_list_roi_requests" in text
    assert "Temporarily unavailable" not in text
    assert route.call_count == 1
