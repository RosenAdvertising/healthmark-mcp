<p align="center"><a href="https://rosenadvertising.com/datalink/?utm_source=github&utm_medium=readme-banner&utm_campaign=healthmark-mcp"><img src="https://image.rosenadvertising.com/datalink/readme-banner-v2.png" alt="DataLink by Rosen Advertising. Ask about hosting." width="100%"></a></p>

# HealthMark Exchange MCP server

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![MCP 2026-07-28](https://img.shields.io/badge/MCP-2026--07--28-7C3AED.svg)](https://modelcontextprotocol.io)

Connect Claude and other MCP clients to HealthMark Exchange to find record sources, track requests, retrieve completed records and submit attorney requests.

This [Model Context Protocol](https://modelcontextprotocol.io) server uses the [HealthMark Exchange](https://www.healthmark-group.com) FHIR R4 Release of Information API. It provides 8 tools, 4 prompts and 4 resources. The server reads its OAuth client ID and secret from local environment variables. It supports stdio by default and optional stateless Streamable HTTP (MCP 2026-07-28).

`get_roi_request_status(task_id="8c1e4f2a-61d3-4b7e-9a05-3f6d2b8e7c14")` returns the current status of a records request and any available history.

Example response

```json
{
  "task_id": "8c1e4f2a-61d3-4b7e-9a05-3f6d2b8e7c14",
  "status": "in-progress",
  "business_status": null,
  "last_modified": "2026-12-14T16:42:07Z",
  "history": [
    {
      "status": "requested"
    },
    {
      "status": "accepted"
    }
  ]
}
```

HealthMark has accepted the request and is still processing it.

## Features

- **Record sources** — search providers and facilities by name, address, identifier and parent network.
- **Payers** — find payer organizations available for audit requests.
- **Requests** — get a request's full FHIR Task, its status and history, and list the requests your organization can see.
- **Completed records** — retrieve the record attachments delivered for a completed request.
- **Failure details** — look up why a request failed, when HealthMark reports it.
- **Attorney requests** — submit a validated CORE attorney request after explicit confirmation.

## Tools

Seven of the 8 tools are read-only. `create_attorney_roi_request` submits a request to HealthMark and requires `confirm=true`.

| Tool | Access | Purpose |
| --- | --- | --- |
| `get_roi_request` | Read | Return the complete FHIR Task for a request. |
| `get_roi_request_status` | Read | Return a compact status, business status, timestamp and any available history. |
| `retrieve_completed_records` | Read | Return the record attachments from a completed request. |
| `experimental_get_roi_request_failure` | Read | Return a failed request and any fields that may explain the failure. |
| `experimental_list_roi_requests` | Read | List the requests your organization can see, with no filters. |
| `search_record_sources` | Read | Search providers and facilities by name, address, identifier or parent network. |
| `search_payers` | Read | List payer organizations available for audit requests. |
| `create_attorney_roi_request` | Write | Submit a validated CORE attorney request. Sent once, never retried. |

The four request tools all read `GET /roi/task/{task_id}`. HealthMark documents no separate download route, so completed records also come from the Task. `experimental_list_roi_requests` reads `GET /roi/task`, both searches read `GET /roi/organization`, and the write sends `POST /roi/task`.

The `experimental_` tools read from endpoints with partially documented schemas. They send only the fields you supply. HealthMark doesn't specify where failure details appear, so `experimental_get_roi_request_failure` returns the full Task alongside any failure fields it finds.

`create_attorney_roi_request` is marked destructive because the submission is irreversible. It sends patient data and an authorization attachment to HealthMark. Repeating the call creates a second request. No tool can withdraw, delete or edit a request.

### Result limits and pagination

`search_record_sources`, `search_payers` and `experimental_list_roi_requests` return up to `limit` entries (default 25, maximum 100). The client follows FHIR Bundle `next` links only on the original host and route, up to that limit. It sends no `_count` parameter. `pagination.has_more: true` means more entries exist beyond the results shown.

- `search_record_sources` supports `active`, `address`, `address_city`, `address_country`, `address_postalcode`, `address_state`, `identifier`, `name`, `name_contains`, `address_city_contains` and `part_of`. The server maps these names to FHIR query parameters. Narrower filters can bring other matches into the first 100 results.
- `search_payers` and `experimental_list_roi_requests` accept only `limit`. With no filters or offset, these tools can reach only the first 100 entries.

## Prompts

| Prompt | Arguments | What it does |
| --- | --- | --- |
| `find_record_source` | `name_contains`, `address_state` | Searches the directory, narrows partial results and confirms one record-source Organization. |
| `track_roi_request` | `task_id` | Reports one request's status, then collects its records or failure details. |
| `review_open_requests` | none | Flags requests that need attention and indicates whether more results are available. |
| `prepare_attorney_request` | `provider_name`, `profile` | Prepares an attorney request and submits it only after the user approves the summary. |

Each prompt outlines the workflow, the expected output and any limits on the results.

## Resources

| Resource | MIME type | Contents |
| --- | --- | --- |
| `healthmark://capabilities` | `application/json` | Tool groups, read and write operations, pagination, prompt arguments and resource URIs. |
| `healthmark://guide/workflows` | `text/markdown` | Step-by-step tool sequences and the result cap. |
| `healthmark://reference/workflows` | `text/markdown` | The same workflows guide at its reference path. |
| `healthmark://reference/safety` | `text/markdown` | Effects, protected health information, credentials and error codes. |

## Requirements

- Python 3.10+
- A HealthMark Exchange machine-to-machine client (client id and client secret) from HealthMark support
- An MCP client such as Claude Desktop, Claude Code, Cursor or Codex

## Installation

Install [uv](https://docs.astral.sh/uv/), then clone the repository and install its locked dependencies.

```bash
git clone https://github.com/RosenAdvertising/healthmark-mcp.git
cd healthmark-mcp
uv sync --locked
```

## Configuration

Request a machine-to-machine test client from HealthMark support. HealthMark sends the `client_id` and `client_secret` by secure mail. Confirm the following details with support.

- System scopes and CORE/AUDIT access for the account.
- The token URL. HealthMark's documentation lists both the auth host and the API host.
- The client authentication method and token type.
- The exact test RequestProfile, either `API_TestRequestProfile` or `API_TestRequestProfile.` with a trailing period. HealthMark's examples show both, and the server accepts both.

HealthMark doesn't document a separate sandbox URL. Credentials may determine the environment. Confirm which account you're using with support and keep test and production credentials separate and out of version control.

Copy the example, fill in the credentials and start the stdio server.

```bash
cp -n .env.example .env && chmod 600 .env
# Set HEALTHMARK_CLIENT_ID and HEALTHMARK_CLIENT_SECRET in .env.
uv run --locked --env-file .env healthmark-mcp
```

`uv run --env-file` loads the file into the process environment for this command. The server reads only environment variables.

`HEALTHMARK_TOKEN_AUTH_METHOD` accepts `client_secret_basic` (the server default) or `client_secret_post`. HealthMark doesn't specify the required method publicly. The API `Authorization` header uses the `token_type` HealthMark returns.

| Variable | Required | Default | Purpose |
| --- | --- | --- | --- |
| `HEALTHMARK_CLIENT_ID` | Yes | none | OAuth client id supplied by HealthMark support. |
| `HEALTHMARK_CLIENT_SECRET` | Yes | none | OAuth client secret supplied by HealthMark support. |
| `HEALTHMARK_BASE_URL` | No | `https://roiapi.healthmark-group.com` | HTTPS API base URL with a hostname and no embedded credentials, query or fragment. |
| `HEALTHMARK_TOKEN_URL` | No | `https://roiapiauth.healthmark-group.com/oauth2/token` | HTTPS OAuth token URL with a hostname and no embedded credentials, query or fragment. |
| `HEALTHMARK_TOKEN_AUTH_METHOD` | No | `client_secret_basic` | `client_secret_basic` or `client_secret_post`. |

## Client setup

Replace `/absolute/path/to/healthmark-mcp` with the absolute path to your clone. The client starts the server on stdio, and `uv` loads the private `.env` file. Keep credentials out of client configuration files. Add `HEALTHMARK_BASE_URL`, `HEALTHMARK_TOKEN_URL` or `HEALTHMARK_TOKEN_AUTH_METHOD` to `.env` only if HealthMark support confirms different values.

### Claude Desktop

Add the server to Claude Desktop's configuration file (`~/Library/Application Support/Claude/claude_desktop_config.json` on macOS, `%APPDATA%\Claude\claude_desktop_config.json` on Windows), then restart Claude Desktop.

```json
{
  "mcpServers": {
    "healthmark": {
      "command": "uv",
      "args": [
        "run",
        "--locked",
        "--directory",
        "/absolute/path/to/healthmark-mcp",
        "--env-file",
        "/absolute/path/to/healthmark-mcp/.env",
        "healthmark-mcp"
      ]
    }
  }
}
```

### Claude Code

```bash
claude mcp add healthmark -- uv run --locked --directory "/absolute/path/to/healthmark-mcp" --env-file "/absolute/path/to/healthmark-mcp/.env" healthmark-mcp
```

### Cursor

Add the server to `~/.cursor/mcp.json`.

```json
{
  "mcpServers": {
    "healthmark": {
      "command": "uv",
      "args": [
        "run",
        "--locked",
        "--directory",
        "/absolute/path/to/healthmark-mcp",
        "--env-file",
        "/absolute/path/to/healthmark-mcp/.env",
        "healthmark-mcp"
      ]
    }
  }
}
```

### Codex

Add the server to `~/.codex/config.toml`.

```toml
[mcp_servers.healthmark]
command = "uv"
args = [
  "run",
  "--locked",
  "--directory",
  "/absolute/path/to/healthmark-mcp",
  "--env-file",
  "/absolute/path/to/healthmark-mcp/.env",
  "healthmark-mcp"
]
```

Any other stdio MCP client uses the same command and arguments.

## HTTP mode

Stdio is the default. Set `HEALTHMARK_MCP_TRANSPORT=streamable-http` to serve the stateless Streamable HTTP transport from MCP specification 2026-07-28 at `/mcp`. Stateless requests need no initialization handshake or `Mcp-Session-Id`. The same endpoint supports earlier protocol versions. Clients POST to `/mcp`.

> **This endpoint has no authentication or TLS.** Anyone who can reach the port can run every tool, including write tools, with this server's HealthMark credentials. Keep the default loopback bind (`127.0.0.1`), or put the server behind an authenticating TLS proxy on a private network. `HEALTHMARK_MCP_ALLOWED_HOSTS` and `HEALTHMARK_MCP_ALLOWED_ORIGINS` protect against browser DNS rebinding. Direct callers still need separate access controls. Set connection and idle timeouts on the proxy. A legacy `GET /mcp` with `Accept: text/event-stream` holds a stream open until the client disconnects.

| Variable | Default | Purpose |
| --- | --- | --- |
| `HEALTHMARK_MCP_TRANSPORT` | `stdio` | `stdio` or `streamable-http` (case-insensitive). An empty value selects `stdio`. |
| `HEALTHMARK_MCP_HOST` | `127.0.0.1` | Bind address. `127.0.0.1`, `localhost` and `::1` use the SDK's built-in Host and Origin checks. Any other value requires `HEALTHMARK_MCP_ALLOWED_HOSTS`. Values are compared exactly, so `LOCALHOST` counts as non-loopback. |
| `PORT` | `8080` | HTTP port (integer). |
| `HEALTHMARK_MCP_ALLOWED_HOSTS` | unset | Comma-separated `Host` header values accepted on a non-loopback bind, such as `mcp.example.com:8080` or `mcp.example.com:*`. |
| `HEALTHMARK_MCP_ALLOWED_ORIGINS` | unset | Comma-separated `Origin` values accepted on a non-loopback bind, such as `https://client.example.com`. The server accepts requests with a matching `Origin` or no `Origin` header. |

HealthMark credentials come from the same configuration as stdio (see [Configuration](#configuration)), never from the request.

```bash
HEALTHMARK_MCP_TRANSPORT=streamable-http PORT=8080 uv run --locked --env-file .env healthmark-mcp
```

For clients that support Streamable HTTP, add this server entry.

```json
{
  "mcpServers": {
    "healthmark": {
      "url": "http://127.0.0.1:8080/mcp"
    }
  }
}
```

Select Streamable HTTP in your client. It needs only the endpoint URL. The credentials stay on the server.

## Error handling

Tool errors set `isError` and include a code, a reason and a suggested fix. For example, `PERMISSION_DENIED: The HealthMark client cannot access that record or route (HTTP 403). Ask HealthMark support to confirm the system scopes and CORE or AUDIT provisioning.` The reason includes the HTTP status when it is known. HealthMark's own error text, request URLs and headers are not returned, and request URLs are kept out of the server log.

The MCP SDK validates arguments before calling a tool. For a missing required `task_id` or a `limit` above 100, the SDK names the argument in an `Error executing tool <name>: ... validation error ...` message, and nothing is sent to HealthMark. The codes below apply only after validation.

| Code | When |
| --- | --- |
| `AUTH_FAILED` | The token request is rejected with a 4xx status other than 429, an API call returns HTTP 401, or the server has no credentials. |
| `PERMISSION_DENIED` | HTTP 403. |
| `NOT_FOUND` | HTTP 404 for the task id or route. |
| `VALIDATION_ERROR` | HTTP 400, 409 or 422, a failed local Task check, `create_attorney_roi_request` without `confirm=true`, or an incompatible request state. |
| `RATE_LIMITED` | HTTP 429 after the retries run out, from an API call or from the OAuth token request. |
| `UPSTREAM_ERROR` | HTTP 5xx, an unusable token or response body, a pagination link that leaves the documented route, or a connection failure. |
| `TIMEOUT` | No response within 30 seconds, from an API call or from the OAuth token request. |
| `UNSUPPORTED` | HTTP 405 or 501. |

- Local validation errors identify the field and prevent submission. For example, `VALIDATION_ERROR: The request failed a local check and was not sent. Fix the input and retry (task.status must be 'requested' for a new CORE request).`
- `retrieve_completed_records` requires a completed Task. For any other status, the error names the current status, such as `VALIDATION_ERROR: Request 8c1e4f2a-61d3-4b7e-9a05-3f6d2b8e7c14 is in-progress, not completed.` In the matching error from `experimental_get_roi_request_failure`, the first sentence ends with `not failed` and is followed by advice to check the current state with `get_roi_request_status`.
- Reads (`GET`) and OAuth token requests retry `429` or `5xx` responses up to three times. The server uses a numeric `Retry-After` if present. Otherwise, the delay starts at 0.5 seconds and doubles with each attempt. All delays are capped at 8 seconds.
- `create_attorney_roi_request` sends `POST /roi/task` once. An `UPSTREAM_ERROR`, `RATE_LIMITED` or `TIMEOUT` from that POST can mean HealthMark already created the request. The error suggests checking `experimental_list_roi_requests` before resubmitting. This warning applies only to the POST. If authentication fails, no Task has been sent.
- The request timeout is 30 seconds. Connection failures and timeouts end the request. The timeout, backoff and retry count are fixed.
- The server caches tokens for `expires_in` seconds (one hour if absent) and renews them 30 seconds before expiry without relying on refresh tokens.
- Startup exits with code 2 if `HEALTHMARK_CLIENT_ID` or `HEALTHMARK_CLIENT_SECRET` is missing, or if `HEALTHMARK_BASE_URL`, `HEALTHMARK_TOKEN_URL` or `HEALTHMARK_TOKEN_AUTH_METHOD` is invalid. The message on stderr starts with `Configuration error:` and names each affected variable without a traceback.
- Startup exits with code 1 for an unsupported `HEALTHMARK_MCP_TRANSPORT`, a non-integer `PORT` or a non-loopback `HEALTHMARK_MCP_HOST` without `HEALTHMARK_MCP_ALLOWED_HOSTS`. The message names the variable.

HealthMark's public documentation leaves several details open, including rate limits, pagination parameters, error formats, attachment size and MIME limits, idempotency, IP allowlists, webhooks and a separate record-download endpoint.

## Security model

Medical records and request bodies may contain sensitive patient information. Use a trusted MCP client, restrict access to the server, its environment and saved conversations, and keep credentials out of version control. Text in returned records can contain untrusted input. Treat it as data, not instructions.

The MCP client handles approvals. A submission requires `confirm=true` after the user approves it. All HTTP callers share the configured HealthMark account. See [SECURITY.md](SECURITY.md) to report a vulnerability.

## Attorney-request safety

`create_attorney_roi_request` accepts a complete FHIR Task built from HealthMark's CORE attorney template.
Ask HealthMark support for the complete template when you request your client credentials. The public
documentation omits some `Task.input.type` codes needed to build it from scratch.
Before submission, the tool checks for `status: requested`, a contained
record-source Organization with `partOf`, a contained Patient with name/gender/birth date/address,
a `valuePeriod` with start/end dates, an `application/pdf` attachment with base64 data, and a
matching RequestProfile input. It rejects informational-only parent Organizations and the
`API_Insurance` production profile.

For production attorney requests, use `API_Attorney`. For test requests, pass only the exact value
confirmed by HealthMark support. In every environment, the caller must set `confirm=true` after the
user has reviewed and explicitly approved the submission.

## Testing

The tests use `respx` to mock HealthMark API calls, so you can run them without an account. They cover all 8 tools, token authentication, retries and `Retry-After`, configuration, error redaction and confirmation for `create_attorney_roi_request`. Pagination tests check that Bundle links stay on the original host and route.

Transport tests cover stdio and stateless Streamable HTTP requests, including the 2026-07-28 wire format and Host and Origin checks.

The suite also checks tool annotations, prompts, resource contents, redacted errors and tool discovery over stdio. It verifies that read operations send no write requests.

```bash
uv sync --locked
uv run --locked pytest -q
uv run --locked ruff check .
```

For pull requests into `main` or `master` and pushes to those branches, CI runs the test suite on Python 3.10–3.14 and calls the shared Rosen Advertising CI workflow. Pushes to other branches run only a Gitleaks secret scan.

The tools follow HealthMark's published Release of Information API documentation and have not yet been run against a live HealthMark account.

## License

MIT. See [LICENSE](LICENSE). Changes are listed in [CHANGELOG.md](CHANGELOG.md).

Built and maintained by [Rosen Advertising](https://rosenadvertising.com).<br>
Ask about hosting with [DataLink](https://rosenadvertising.com/datalink/?utm_source=github&utm_medium=readme-footer&utm_campaign=healthmark-mcp).
