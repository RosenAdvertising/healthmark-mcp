from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
import respx
from mcp import Client
from mcp_types import LATEST_PROTOCOL_VERSION, CallToolResult, TextContent

from healthmark_mcp import server
from healthmark_mcp.client import HealthMarkClient
from tests.conftest import BASE_URL, call_tool


@pytest.mark.asyncio
async def test_server_declares_2026_07_28_protocol_version() -> None:
    async with Client(server.mcp, raise_exceptions=True) as client:
        assert client.protocol_version == "2026-07-28"
        assert client.protocol_version == LATEST_PROTOCOL_VERSION


@pytest.mark.asyncio
async def test_tool_catalog_has_descriptions_and_confirm_guard() -> None:
    async with Client(server.mcp, raise_exceptions=True) as client:
        listing = await client.list_tools()

    expected = {
        "get_roi_request",
        "get_roi_request_status",
        "retrieve_completed_records",
        "experimental_get_roi_request_failure",
        "experimental_list_roi_requests",
        "search_record_sources",
        "search_payers",
        "create_attorney_roi_request",
    }
    tools = {tool.name: tool for tool in listing.tools}
    assert set(tools) == expected
    for tool in tools.values():
        assert tool.description
        assert "\n" not in tool.description
        for schema in tool.input_schema.get("properties", {}).values():
            assert schema.get("description")
        assert tool.title
        assert tool.annotations is not None
        hints = tool.annotations.model_dump(by_alias=True, exclude_unset=True)
        for hint in ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"):
            assert type(hints[hint]) is bool, (tool.name, hint)
        assert hints["openWorldHint"] is True
        if tool.name != "create_attorney_roi_request":
            assert tool.annotations.read_only_hint is True
            assert tool.annotations.destructive_hint is False
    # The submission cannot be withdrawn, so its effect is irreversible: destructive write.
    submit = tools["create_attorney_roi_request"].annotations
    assert submit is not None
    assert submit.read_only_hint is False
    assert submit.destructive_hint is True
    assert submit.idempotent_hint is False
    confirm_schema = tools["create_attorney_roi_request"].input_schema["properties"]["confirm"]
    assert confirm_schema["default"] is False
    assert "explicitly approves" in confirm_schema["description"]


@pytest.mark.asyncio
async def test_get_roi_request_makes_mocked_round_trip(
    configured_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
) -> None:
    respx_mock.get(f"{BASE_URL}/roi/task/task-1").mock(
        return_value=httpx.Response(
            200, json={"resourceType": "Task", "id": "task-1", "status": "accepted"}
        )
    )

    result = await call_tool("get_roi_request", {"task_id": "task-1"})

    assert result.structured_content["task"]["id"] == "task-1"


@pytest.mark.asyncio
async def test_get_roi_request_status_makes_mocked_round_trip(
    configured_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
) -> None:
    respx_mock.get(f"{BASE_URL}/roi/task/task-2").mock(
        return_value=httpx.Response(
            200,
            json={
                "resourceType": "Task",
                "id": "task-2",
                "status": "in-progress",
                "lastModified": "2026-08-01T12:00:00Z",
                "statusHistory": [{"status": "accepted"}],
            },
        )
    )

    result = await call_tool("get_roi_request_status", {"task_id": "task-2"})

    assert result.structured_content["status"] == "in-progress"
    assert result.structured_content["history"] == [{"status": "accepted"}]


@pytest.mark.asyncio
async def test_retrieve_completed_records_makes_mocked_round_trip(
    configured_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
) -> None:
    output = [{"type": {"text": "Records"}, "valueAttachment": {"data": "cGRm"}}]
    respx_mock.get(f"{BASE_URL}/roi/task/task-3").mock(
        return_value=httpx.Response(
            200,
            json={
                "resourceType": "Task",
                "id": "task-3",
                "status": "completed",
                "output": output,
            },
        )
    )

    result = await call_tool("retrieve_completed_records", {"task_id": "task-3"})

    assert result.structured_content["output"] == output


@pytest.mark.asyncio
async def test_experimental_failure_tool_makes_mocked_round_trip(
    configured_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
) -> None:
    respx_mock.get(f"{BASE_URL}/roi/task/task-4").mock(
        return_value=httpx.Response(
            200,
            json={
                "resourceType": "Task",
                "id": "task-4",
                "status": "failed",
                "statusReason": {"text": "Patient could not be matched"},
            },
        )
    )

    result = await call_tool("experimental_get_roi_request_failure", {"task_id": "task-4"})

    assert result.structured_content["error_details"]["statusReason"]["text"] == (
        "Patient could not be matched"
    )


@pytest.mark.asyncio
async def test_experimental_list_roi_requests_makes_mocked_round_trip(
    configured_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
) -> None:
    respx_mock.get(f"{BASE_URL}/roi/task").mock(
        return_value=httpx.Response(
            200,
            json={
                "resourceType": "Bundle",
                "type": "searchset",
                "entry": [{"resource": {"resourceType": "Task", "id": "task-5"}}],
            },
        )
    )

    result = await call_tool("experimental_list_roi_requests", {"limit": 10})

    assert result.structured_content["resources"][0]["id"] == "task-5"
    assert result.structured_content["pagination"]["limit"] == 10


@pytest.mark.asyncio
async def test_search_record_sources_translates_documented_filters(
    configured_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
) -> None:
    route = respx_mock.get(f"{BASE_URL}/roi/organization").mock(
        return_value=httpx.Response(
            200,
            json={
                "resourceType": "Bundle",
                "type": "searchset",
                "entry": [
                    {
                        "resource": {
                            "resourceType": "Organization",
                            "id": "org-1",
                            "partOf": {"reference": "Organization/network"},
                        }
                    }
                ],
            },
        )
    )

    result = await call_tool(
        "search_record_sources",
        {"active": True, "name_contains": "Mercy", "address_city": "Example City", "limit": 5},
    )

    assert result.structured_content["resources"][0]["id"] == "org-1"
    params = route.calls[0].request.url.params
    assert params["active"] == "true"
    assert params["name:contains"] == "Mercy"
    assert params["address-city"] == "Example City"
    assert "_count" not in params


@pytest.mark.asyncio
async def test_search_payers_uses_fixed_documented_tag(
    configured_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
) -> None:
    route = respx_mock.get(f"{BASE_URL}/roi/organization").mock(
        return_value=httpx.Response(
            200,
            json={
                "resourceType": "Bundle",
                "type": "searchset",
                "entry": [{"resource": {"resourceType": "Organization", "id": "payer-1"}}],
            },
        )
    )

    result = await call_tool("search_payers", {"limit": 4})

    assert result.structured_content["resources"][0]["id"] == "payer-1"
    assert route.calls[0].request.url.params["_tag"] == server.PAYER_TAG


@pytest.mark.asyncio
async def test_create_attorney_roi_request_requires_confirmation_before_round_trip(
    configured_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
    attorney_task: dict[str, Any],
) -> None:
    route = respx_mock.post(f"{BASE_URL}/roi/task").mock(
        return_value=httpx.Response(
            201,
            json={"resourceType": "Task", "id": "created-1", "status": "requested"},
        )
    )

    refused = await server.create_attorney_roi_request(
        task=attorney_task,
        request_profile="API_Attorney",
        confirm=False,
    )
    assert isinstance(refused, CallToolResult)
    assert refused.is_error is True
    assert isinstance(refused.content[0], TextContent)
    assert refused.content[0].text.startswith("VALIDATION_ERROR: confirm must be true")
    assert not route.called

    result = await call_tool(
        "create_attorney_roi_request",
        {"task": attorney_task, "request_profile": "API_Attorney", "confirm": True},
    )

    assert result.structured_content["task"]["id"] == "created-1"
    assert json.loads(route.calls[0].request.content) == attorney_task


@pytest.mark.asyncio
async def test_tool_error_is_coded_and_redacted(
    configured_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
) -> None:
    respx_mock.get(f"{BASE_URL}/roi/task/forbidden").mock(
        return_value=httpx.Response(403, json={"message": "Scope does not permit this request"})
    )

    async with Client(server.mcp) as client:
        result = await client.call_tool("get_roi_request", {"task_id": "forbidden"})

    assert result.is_error is True
    assert isinstance(result.content[0], TextContent)
    text = result.content[0].text
    assert text.startswith("PERMISSION_DENIED: ")
    assert "(HTTP 403)" in text
    assert "Scope does not permit this request" not in text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool", "task_id", "returned_id", "expected"),
    [
        (
            "retrieve_completed_records",
            "task-6",
            "task-6",
            "VALIDATION_ERROR: Request task-6 is in-progress, not completed. ",
        ),
        (
            "experimental_get_roi_request_failure",
            "task-7",
            "task 7: <unsafe>",
            "VALIDATION_ERROR: Request (id withheld) is in-progress, not failed. ",
        ),
    ],
)
async def test_state_mismatch_is_coded(
    configured_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
    tool: str,
    task_id: str,
    returned_id: str,
    expected: str,
) -> None:
    respx_mock.get(f"{BASE_URL}/roi/task/{task_id}").mock(
        return_value=httpx.Response(
            200, json={"resourceType": "Task", "id": returned_id, "status": "in-progress"}
        )
    )

    async with Client(server.mcp) as client:
        result = await client.call_tool(tool, {"task_id": task_id})

    assert result.is_error is True
    assert isinstance(result.content[0], TextContent)
    assert result.content[0].text.startswith(expected)


@pytest.mark.asyncio
async def test_task_validation_error_names_the_problem(
    configured_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
    attorney_task: dict[str, Any],
) -> None:
    route = respx_mock.post(f"{BASE_URL}/roi/task")
    attorney_task["status"] = "draft"

    async with Client(server.mcp) as client:
        result = await client.call_tool(
            "create_attorney_roi_request",
            {"task": attorney_task, "request_profile": "API_Attorney", "confirm": True},
        )

    assert result.is_error is True
    assert isinstance(result.content[0], TextContent)
    text = result.content[0].text
    assert text.startswith("VALIDATION_ERROR: The request failed a local check and was not sent.")
    assert "task.status must be 'requested'" in text
    assert not route.called


def test_main_reports_missing_credentials_without_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("HEALTHMARK_CLIENT_ID", raising=False)
    monkeypatch.delenv("HEALTHMARK_CLIENT_SECRET", raising=False)
    run_called = False

    def fake_run(*_: Any, **__: Any) -> None:
        nonlocal run_called
        run_called = True

    monkeypatch.setattr(server.mcp, "run", fake_run)

    with pytest.raises(SystemExit) as exc_info:
        server.main()

    captured = capsys.readouterr()
    assert exc_info.value.code == 2
    assert "HEALTHMARK_CLIENT_ID" in captured.err
    assert "HEALTHMARK_CLIENT_SECRET" in captured.err
    assert "Traceback" not in captured.err
    assert not run_called
