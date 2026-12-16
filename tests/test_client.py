from __future__ import annotations

import httpx
import pytest
import respx

from healthmark_mcp.client import HealthMarkAPIError, HealthMarkClient
from healthmark_mcp.config import HealthMarkSettings
from tests.conftest import BASE_URL, TOKEN_URL


@pytest.mark.asyncio
async def test_client_happy_path_authenticates_and_gets_task(
    api_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
) -> None:
    task_route = respx_mock.get(f"{BASE_URL}/roi/task/task-123").mock(
        return_value=httpx.Response(
            200, json={"resourceType": "Task", "id": "task-123", "status": "in-progress"}
        )
    )

    task = await api_client.get_task("task-123")

    assert task["id"] == "task-123"
    assert mock_token.calls[0].request.headers["Authorization"].startswith("Basic ")
    assert task_route.calls[0].request.headers["Authorization"] == "Bearer mock-access-token"


@pytest.mark.asyncio
async def test_client_surfaces_auth_failure_message(
    api_client: HealthMarkClient, respx_mock: respx.MockRouter
) -> None:
    respx_mock.post(TOKEN_URL).mock(
        return_value=httpx.Response(
            401, json={"error": "invalid_client", "error_description": "Client is not authorized"}
        )
    )

    with pytest.raises(HealthMarkAPIError, match="Client is not authorized") as exc_info:
        await api_client.get_task("task-123")

    assert exc_info.value.status_code == 401


@pytest.mark.asyncio
async def test_client_retries_429_with_retry_after(
    settings: HealthMarkSettings,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
) -> None:
    delays: list[float] = []

    async def record_sleep(delay: float) -> None:
        delays.append(delay)

    client = HealthMarkClient(settings, sleep=record_sleep)
    route = respx_mock.get(f"{BASE_URL}/roi/task/task-429").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "0.25"}, json={"message": "Slow down"}),
            httpx.Response(
                200, json={"resourceType": "Task", "id": "task-429", "status": "accepted"}
            ),
        ]
    )
    try:
        task = await client.get_task("task-429")
    finally:
        await client.aclose()

    assert task["status"] == "accepted"
    assert route.call_count == 2
    assert delays == [0.25]


@pytest.mark.asyncio
async def test_client_retries_500_and_surfaces_final_vendor_error(
    settings: HealthMarkSettings,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
) -> None:
    client = HealthMarkClient(settings)
    route = respx_mock.get(f"{BASE_URL}/roi/task/task-500").mock(
        return_value=httpx.Response(
            500,
            json={
                "resourceType": "OperationOutcome",
                "issue": [{"diagnostics": "Temporary upstream failure"}],
            },
        )
    )
    try:
        with pytest.raises(HealthMarkAPIError, match="Temporary upstream failure"):
            await client.get_task("task-500")
    finally:
        await client.aclose()

    assert route.call_count == settings.max_attempts


@pytest.mark.asyncio
async def test_client_paginates_using_only_vendor_next_links(
    api_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
) -> None:
    route = respx_mock.get(f"{BASE_URL}/roi/task").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "resourceType": "Bundle",
                    "type": "searchset",
                    "total": 3,
                    "entry": [{"resource": {"resourceType": "Task", "id": "one"}}],
                    "link": [{"relation": "next", "url": f"{BASE_URL}/roi/task?page=2"}],
                },
            ),
            httpx.Response(
                200,
                json={
                    "resourceType": "Bundle",
                    "type": "searchset",
                    "entry": [
                        {"resource": {"resourceType": "Task", "id": "two"}},
                        {"resource": {"resourceType": "Task", "id": "three"}},
                    ],
                },
            ),
        ]
    )

    result = await api_client.list_tasks(limit=3)

    assert [resource["id"] for resource in result["resources"]] == ["one", "two", "three"]
    assert result["pagination"] == {
        "limit": 3,
        "returned": 3,
        "pages_fetched": 2,
        "total": 3,
        "has_more": False,
    }
    assert route.call_count == 2
    assert route.calls[1].request.url.query == b"page=2"


@pytest.mark.asyncio
async def test_client_rejects_pagination_to_another_host(
    api_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
) -> None:
    respx_mock.get(f"{BASE_URL}/roi/task").mock(
        return_value=httpx.Response(
            200,
            json={
                "resourceType": "Bundle",
                "entry": [],
                "link": [{"relation": "next", "url": "https://attacker.invalid/roi/task"}],
            },
        )
    )

    with pytest.raises(HealthMarkAPIError, match="changed host"):
        await api_client.list_tasks(limit=2)
