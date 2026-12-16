"""In-process Streamable HTTP checks against create_serve_app()."""

from __future__ import annotations

import importlib
import importlib.metadata
import json
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
import respx
from mcp import Client
from mcp.types import TextContent

from healthmark_mcp import server
from healthmark_mcp.client import HealthMarkAPIError, HealthMarkClient
from tests.conftest import BASE_URL

PROTOCOL_VERSION = "2026-07-28"
PROTOCOL_VERSION_META_KEY = "io.modelcontextprotocol/protocolVersion"
CLIENT_CAPABILITIES_META_KEY = "io.modelcontextprotocol/clientCapabilities"
CLIENT_INFO_META_KEY = "io.modelcontextprotocol/clientInfo"
SERVER_INFO_META_KEY = "io.modelcontextprotocol/serverInfo"


def _exit_message(exc: SystemExit) -> str:
    return exc.code if isinstance(exc.code, str) else str(exc)


def _modern_request(
    method: str,
    params: dict[str, Any] | None = None,
) -> tuple[dict[str, str], dict[str, Any]]:
    request_params = dict(params or {})
    request_params["_meta"] = {
        PROTOCOL_VERSION_META_KEY: PROTOCOL_VERSION,
        CLIENT_CAPABILITIES_META_KEY: {},
        CLIENT_INFO_META_KEY: {"name": "healthmark-http-test", "version": "0"},
    }
    headers = {
        "accept": "application/json, text/event-stream",
        "content-type": "application/json",
        "mcp-protocol-version": PROTOCOL_VERSION,
        "mcp-method": method,
    }
    if method in {"tools/call", "prompts/get"}:
        headers["mcp-name"] = str(request_params["name"])
    elif method == "resources/read":
        headers["mcp-name"] = str(request_params["uri"])
    return headers, {
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
        "params": request_params,
    }


def _json_body(response: httpx.Response) -> dict[str, Any]:
    content_type = response.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        data = [
            line.removeprefix("data:").strip()
            for line in response.text.splitlines()
            if line.startswith("data:")
        ]
        assert data, response.text
        return json.loads(data[-1])
    return response.json()


@asynccontextmanager
async def _client(app: Any, base_url: str) -> AsyncIterator[httpx.AsyncClient]:
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=base_url) as client:
            yield client


async def _post(
    client: httpx.AsyncClient,
    method: str,
    params: dict[str, Any] | None = None,
    *,
    header_overrides: dict[str, str] | None = None,
) -> httpx.Response:
    headers, body = _modern_request(method, params)
    if header_overrides:
        headers.update(header_overrides)
    return await client.post("/mcp", headers=headers, json=body)


@pytest.mark.asyncio
async def test_http_tools_list_matches_stdio_server() -> None:
    async with Client(server.mcp) as stdio:
        listing = await stdio.list_tools()
    stdio_tools = {tool.name: tool.input_schema for tool in listing.tools}

    app = server.create_serve_app()
    async with _client(app, "http://127.0.0.1:8080") as client:
        response = await _post(client, "tools/list")

    assert response.status_code == 200, response.text
    result = _json_body(response)["result"]
    http_tools = {tool["name"]: tool["inputSchema"] for tool in result["tools"]}
    assert http_tools == stdio_tools


@pytest.mark.asyncio
async def test_http_read_tool_uses_vendor_mocks(
    configured_client: HealthMarkClient,
    respx_mock: respx.MockRouter,
    mock_token: respx.Route,
) -> None:
    respx_mock.get(f"{BASE_URL}/roi/task/task-1").mock(
        return_value=httpx.Response(
            200, json={"resourceType": "Task", "id": "task-1", "status": "accepted"}
        )
    )
    app = server.create_serve_app()
    async with _client(app, "http://127.0.0.1:8080") as client:
        response = await _post(
            client,
            "tools/call",
            {"name": "get_roi_request", "arguments": {"task_id": "task-1"}},
        )

    assert response.status_code == 200, response.text
    result = _json_body(response)["result"]
    assert result["isError"] is False
    assert result["structuredContent"]["task"]["id"] == "task-1"
    assert configured_client is server._get_client()


@pytest.mark.asyncio
async def test_http_responses_are_stateless() -> None:
    app = server.create_serve_app()
    async with _client(app, "http://127.0.0.1:8080") as client:
        first = await _post(client, "tools/list")
        second = await _post(
            client,
            "tools/list",
            header_overrides={"mcp-session-id": "not-a-session"},
        )

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert "mcp-session-id" not in first.headers
    assert "mcp-session-id" not in second.headers
    assert _json_body(first)["result"]["tools"] == _json_body(second)["result"]["tools"]


def test_bogus_transport_exits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HEALTHMARK_MCP_TRANSPORT", "bogus")
    with pytest.raises(SystemExit) as exc_info:
        server.main()
    message = _exit_message(exc_info.value)
    assert "bogus" in message
    assert "stdio" in message
    assert "streamable-http" in message


@pytest.mark.asyncio
async def test_default_transport_is_stdio(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HEALTHMARK_MCP_TRANSPORT", raising=False)
    monkeypatch.setenv("HEALTHMARK_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("HEALTHMARK_CLIENT_SECRET", "test-client-secret")
    calls: list[dict[str, Any]] = []

    def fake_run(*args: Any, **kwargs: Any) -> None:
        calls.append({"args": args, "kwargs": kwargs})

    monkeypatch.setattr(server.mcp, "run", fake_run)
    try:
        server.main()
        assert calls == [{"args": (), "kwargs": {"transport": "stdio"}}]
        assert server._requested_transport() == "stdio"
    finally:
        client = server._client
        server._set_client(None)
        if client is not None:
            await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("raw_transport", ["", "   ", "\n"])
async def test_empty_transport_selects_stdio(
    monkeypatch: pytest.MonkeyPatch, raw_transport: str
) -> None:
    monkeypatch.setenv("HEALTHMARK_MCP_TRANSPORT", raw_transport)
    monkeypatch.setenv("HEALTHMARK_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("HEALTHMARK_CLIENT_SECRET", "test-client-secret")
    calls: list[dict[str, Any]] = []

    def fake_run(*args: Any, **kwargs: Any) -> None:
        calls.append({"args": args, "kwargs": kwargs})

    monkeypatch.setattr(server.mcp, "run", fake_run)
    try:
        server.main()
        assert calls == [{"args": (), "kwargs": {"transport": "stdio"}}]
        assert server._requested_transport() == "stdio"
    finally:
        client = server._client
        server._set_client(None)
        if client is not None:
            await client.aclose()


def test_port_must_be_an_integer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PORT", "nope")
    with pytest.raises(SystemExit) as exc_info:
        server._port()
    assert "PORT" in _exit_message(exc_info.value)
    assert "nope" in _exit_message(exc_info.value)


@pytest.mark.asyncio
async def test_allowed_hosts_refuse_other_host_and_bad_origin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HEALTHMARK_MCP_HOST", "10.1.2.3")
    monkeypatch.setenv("HEALTHMARK_MCP_ALLOWED_HOSTS", "mcp.example")
    monkeypatch.setenv("HEALTHMARK_MCP_ALLOWED_ORIGINS", "https://app.example")
    app = server.create_serve_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://other.example"
        ) as other:
            refused = await _post(other, "tools/list")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://mcp.example"
        ) as allowed_client:
            bad_origin = await _post(
                allowed_client,
                "tools/list",
                header_overrides={"origin": "https://evil.example"},
            )
            allowed = await _post(
                allowed_client,
                "tools/list",
                header_overrides={"origin": "https://app.example"},
            )
    assert refused.status_code == 421
    assert bad_origin.status_code == 403
    assert allowed.status_code == 200, allowed.text


def test_non_loopback_host_without_allowed_hosts_exits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HEALTHMARK_MCP_HOST", "10.1.2.3")
    monkeypatch.delenv("HEALTHMARK_MCP_ALLOWED_HOSTS", raising=False)
    with pytest.raises(SystemExit) as exc_info:
        server.create_serve_app()
    assert "HEALTHMARK_MCP_ALLOWED_HOSTS" in _exit_message(exc_info.value)


@pytest.mark.parametrize("raw_host", ["", "   ", "\n"])
def test_empty_host_yields_loopback(monkeypatch: pytest.MonkeyPatch, raw_host: str) -> None:
    monkeypatch.setenv("HEALTHMARK_MCP_HOST", raw_host)
    assert server._host() == "127.0.0.1"


def test_uppercase_localhost_is_non_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HEALTHMARK_MCP_HOST", "LOCALHOST")
    monkeypatch.delenv("HEALTHMARK_MCP_ALLOWED_HOSTS", raising=False)
    assert server._host() == "LOCALHOST"
    with pytest.raises(SystemExit) as exc_info:
        server.create_serve_app()
    assert "HEALTHMARK_MCP_ALLOWED_HOSTS" in _exit_message(exc_info.value)


def test_server_import_survives_missing_distribution(monkeypatch: pytest.MonkeyPatch) -> None:
    def _missing(distribution_name: str) -> str:
        raise importlib.metadata.PackageNotFoundError(distribution_name)

    monkeypatch.setattr(importlib.metadata, "version", _missing)
    original = sys.modules["healthmark_mcp.server"]
    sys.modules.pop("healthmark_mcp.server")
    try:
        imported = importlib.import_module("healthmark_mcp.server")
        assert imported.mcp.name == "healthmark-exchange"
    finally:
        sys.modules["healthmark_mcp.server"] = original


@pytest.mark.asyncio
async def test_get_and_delete_are_rejected_and_discover_names_version() -> None:
    app = server.create_serve_app()
    headers = {"mcp-protocol-version": PROTOCOL_VERSION, "accept": "application/json"}
    async with _client(app, "http://127.0.0.1:8080") as client:
        get_response = await client.get("/mcp", headers=headers)
        delete_response = await client.delete("/mcp", headers=headers)
        discover = await _post(client, "server/discover")

    assert get_response.status_code == 405
    assert delete_response.status_code == 405
    assert discover.status_code == 200, discover.text
    result = _json_body(discover)["result"]
    assert PROTOCOL_VERSION in result["supportedVersions"]
    version = result["_meta"][SERVER_INFO_META_KEY]["version"]
    assert isinstance(version, str) and version


@pytest.mark.asyncio
async def test_stateless_lifespan_runs_once_per_process_not_per_request() -> None:
    low = server.mcp._lowlevel_server
    original = low.lifespan
    enters = 0

    @asynccontextmanager
    async def counting(app: Any) -> AsyncIterator[Any]:
        nonlocal enters
        enters += 1
        async with original(app) as state:
            yield state

    low.lifespan = counting
    try:
        app = server.create_serve_app()
        async with _client(app, "http://127.0.0.1:8080") as client:
            first = await _post(client, "tools/list")
            second = await _post(client, "tools/list")
        assert first.status_code == 200
        assert second.status_code == 200
        assert enters == 1
    finally:
        low.lifespan = original


def test_healthmark_api_error_remains_runtime_error() -> None:
    assert issubclass(HealthMarkAPIError, RuntimeError)


@pytest.mark.asyncio
async def test_unconfirmed_create_returns_confirm_message(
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

    async with Client(server.mcp) as client:
        refused = await client.call_tool(
            "create_attorney_roi_request",
            {"task": attorney_task, "request_profile": "API_Attorney", "confirm": False},
        )

    assert refused.is_error is True
    assert isinstance(refused.content[0], TextContent)
    assert "confirm must be true" in refused.content[0].text
    assert not route.called
