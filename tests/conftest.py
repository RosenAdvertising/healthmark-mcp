from __future__ import annotations

import re
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import respx
from mcp import Client

from healthmark_mcp import server
from healthmark_mcp.client import HealthMarkClient
from healthmark_mcp.config import HealthMarkSettings

BASE_URL = "https://roiapi.healthmark-group.com"
TOKEN_URL = httpx.URL("https://roiapiauth.healthmark-group.com/oauth2/token")
TEST_CREDENTIAL = "test-client-secret"
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def settings() -> HealthMarkSettings:
    return HealthMarkSettings(
        client_id="test-client-id",
        client_secret=TEST_CREDENTIAL,
        max_attempts=4,
        backoff_base_seconds=0,
    )


@pytest.fixture
async def api_client(settings: HealthMarkSettings) -> AsyncIterator[HealthMarkClient]:
    async def no_sleep(_: float) -> None:
        return None

    client = HealthMarkClient(settings, sleep=no_sleep)
    yield client
    await client.aclose()


@pytest.fixture
async def configured_client(api_client: HealthMarkClient) -> AsyncIterator[HealthMarkClient]:
    server._set_client(api_client)
    yield api_client
    server._set_client(None)


@pytest.fixture
def mock_token(respx_mock: respx.MockRouter) -> respx.Route:
    return respx_mock.post(TOKEN_URL).mock(
        return_value=httpx.Response(
            200,
            json={"access_token": "mock-access-token", "token_type": "Bearer", "expires_in": 3600},
        )
    )


@pytest.fixture
def attorney_task() -> dict[str, Any]:
    return {
        "resourceType": "Task",
        "status": "requested",
        "contained": [
            {
                "resourceType": "Organization",
                "id": "record-source",
                "name": "Example Medical Center",
                "partOf": {"reference": "Organization/network-1"},
            },
            {
                "resourceType": "Patient",
                "id": "patient",
                "name": [{"family": "Example", "given": ["Pat"]}],
                "gender": "unknown",
                "birthDate": "1980-01-01",
                "address": [{"city": "Example City", "state": "TX"}],
            },
        ],
        "owner": {"reference": "#record-source"},
        "input": [
            {
                "type": {"text": "Date range"},
                "valuePeriod": {"start": "2024-01-01", "end": "2024-12-31"},
            },
            {
                "type": {"text": "Authorization"},
                "valueAttachment": {"contentType": "application/pdf", "data": "JVBERi0xLjQ="},
            },
            {
                "type": {"text": "RequestProfile"},
                "valueString": "API_Attorney",
            },
        ],
    }


async def call_tool(name: str, arguments: dict[str, Any]) -> Any:
    async with Client(server.mcp, raise_exceptions=True) as client:
        return await client.call_tool(name, arguments)


def _bundle(resource_type: str, ids: list[str]) -> dict[str, Any]:
    return {
        "resourceType": "Bundle",
        "type": "searchset",
        "total": len(ids),
        "entry": [{"resource": {"resourceType": resource_type, "id": item}} for item in ids],
    }


def _synthetic_read(path: str) -> dict[str, Any]:
    """Synthetic HealthMark Exchange FHIR payloads for offline reads."""
    if match := re.fullmatch(r"/roi/task/([^/]+)", path):
        task_id = match[1]
        status = {"task-completed": "completed", "task-failed": "failed"}.get(
            task_id, "in-progress"
        )
        task: dict[str, Any] = {
            "resourceType": "Task",
            "id": task_id,
            "status": status,
            "lastModified": "2026-12-01T12:00:00Z",
        }
        if status == "completed":
            task["output"] = [{"type": {"text": "Records"}, "valueAttachment": {"data": "cGRm"}}]
        if status == "failed":
            task["statusReason"] = {"text": "Synthetic patient match failure"}
        return task
    if path == "/roi/task":
        return _bundle("Task", ["task-1001", "task-completed"])
    if path == "/roi/organization":
        return _bundle("Organization", ["org-1001"])
    return {"resourceType": "OperationOutcome", "issue": []}


def _failure(code: str, marker: str) -> Callable[[httpx.Request], httpx.Response]:
    """Simulated vendor failures that carry a marker the server must not echo."""
    statuses = {
        "AUTH_FAILED": 401,
        "PERMISSION_DENIED": 403,
        "NOT_FOUND": 404,
        "VALIDATION_ERROR": 400,
        "RATE_LIMITED": 429,
        "UPSTREAM_ERROR": 502,
        "UNSUPPORTED": 501,
    }

    def respond(request: httpx.Request) -> httpx.Response:
        if code == "TIMEOUT":
            raise httpx.ReadTimeout(marker, request=request)
        body = {
            "resourceType": "OperationOutcome",
            "issue": [{"severity": "error", "diagnostics": marker}],
        }
        return httpx.Response(
            statuses[code], json=body, headers={"X-Debug": marker, "Retry-After": "0"}
        )

    return respond


@pytest.fixture
def gold_adapter() -> Callable[[dict[str, Any]], Any]:
    """Factory for the shared offline contract: real server, in-memory client, mock vendor."""

    @asynccontextmanager
    async def factory(contract: dict[str, Any]) -> AsyncIterator[SimpleNamespace]:
        mutations: list[tuple[str, str]] = []
        failure: dict[str, Callable[[httpx.Request], httpx.Response] | None] = {"next": None}

        def token(_: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "access_token": "synthetic-token",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                },
            )

        def vendor(request: httpx.Request) -> httpx.Response:
            if request.method not in {"GET", "HEAD"}:
                mutations.append((request.method, request.url.path))
                return httpx.Response(201, json={"resourceType": "Task", "id": "created-1001"})
            if failure["next"] is not None:
                return failure["next"](request)
            return httpx.Response(200, json=_synthetic_read(request.url.path))

        async def error_probe(code: str, marker: str) -> str:
            failure["next"] = _failure(code, marker)
            try:
                result = await adapter.client.call_tool(
                    "get_roi_request", {"task_id": "task-probe"}
                )
            finally:
                failure["next"] = None
            assert result.is_error is True
            return result.content[0].text

        async def no_sleep(_: float) -> None:
            return None

        stdio_env = {
            "HEALTHMARK_CLIENT_ID": "synthetic-client-id",
            "HEALTHMARK_CLIENT_SECRET": "synthetic-client-secret",
            "PYTHONPATH": str(ROOT),
        }
        settings = HealthMarkSettings(
            client_id=stdio_env["HEALTHMARK_CLIENT_ID"],
            client_secret=stdio_env["HEALTHMARK_CLIENT_SECRET"],
            max_attempts=1,
            backoff_base_seconds=0,
        )
        api_client = HealthMarkClient(settings, sleep=no_sleep)
        server._set_client(api_client)
        try:
            with respx.mock(assert_all_called=False) as router:
                router.post(TOKEN_URL).mock(side_effect=token)
                router.route(url__startswith=BASE_URL).mock(side_effect=vendor)
                async with Client(server.mcp, cache=None) as client:
                    adapter = SimpleNamespace(
                        server=server.mcp,
                        client=client,
                        mutations=mutations,
                        error_probe=error_probe,
                        metadata=server.TOOL_METADATA,
                        stdio="healthmark_mcp.server:main",
                        stdio_env=stdio_env,
                        prompt_samples={
                            "find_record_source": {
                                "name_contains": "Mercy",
                                "address_state": "TX",
                            },
                            "track_roi_request": {"task_id": "task-1001"},
                            "review_open_requests": {},
                            "prepare_attorney_request": {
                                "provider_name": "Mercy",
                                "profile": "API_Attorney",
                            },
                        },
                        tool_samples={
                            "get_roi_request": {"task_id": "task-1001"},
                            "get_roi_request_status": {"task_id": "task-1001"},
                            "retrieve_completed_records": {"task_id": "task-completed"},
                            "experimental_get_roi_request_failure": {"task_id": "task-failed"},
                            "experimental_list_roi_requests": {"limit": 5},
                            "search_record_sources": {"name_contains": "Mercy", "limit": 5},
                            "search_payers": {"limit": 5},
                        },
                    )
                    yield adapter
        finally:
            server._set_client(None)
            await api_client.aclose()

    return factory
