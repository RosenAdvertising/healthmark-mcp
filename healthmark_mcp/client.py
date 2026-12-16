"""Thin asynchronous HTTP client for HealthMark Exchange."""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urljoin, urlsplit

import anyio
import httpx

from healthmark_mcp.config import BASIC_AUTH, HealthMarkSettings

Sleep = Callable[[float], Awaitable[None]]

SAFE_RETRY_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class HealthMarkAPIError(RuntimeError):
    """An error returned by HealthMark Exchange or an invalid vendor response.

    The message keeps vendor detail for local debugging only. The MCP tools map
    this exception to a redacted public message and never return its text.
    """

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        token_request: bool = False,
        method: str | None = None,
        timed_out: bool = False,
    ) -> None:
        self.status_code = status_code
        self.token_request = token_request
        self.method = method
        self.timed_out = timed_out
        prefix = f"HealthMark API error ({status_code})" if status_code else "HealthMark API error"
        super().__init__(f"{prefix}: {message}")


@dataclass(frozen=True, slots=True)
class _AccessToken:
    value: str
    token_type: str
    expires_at: float


def _vendor_error_message(response: httpx.Response) -> str:
    """Return the most useful vendor-provided error text without hiding the body."""
    try:
        payload = response.json()
    except ValueError:
        return response.text.strip() or response.reason_phrase

    if isinstance(payload, dict):
        issues = payload.get("issue")
        if isinstance(issues, list):
            diagnostics: list[str] = []
            for issue in issues:
                if not isinstance(issue, dict):
                    continue
                detail = issue.get("diagnostics")
                if not detail and isinstance(issue.get("details"), dict):
                    detail = issue["details"].get("text")
                if detail:
                    diagnostics.append(str(detail))
            if diagnostics:
                return "; ".join(diagnostics)

        for key in ("error_description", "message", "detail", "error", "title"):
            if payload.get(key):
                return str(payload[key])

    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


class HealthMarkClient:
    """Authenticate with and call the documented HealthMark Exchange routes."""

    def __init__(
        self,
        settings: HealthMarkSettings,
        *,
        http_client: httpx.AsyncClient | None = None,
        sleep: Sleep = anyio.sleep,
    ) -> None:
        self.settings = settings
        self._http = http_client or httpx.AsyncClient(timeout=30.0)
        self._owns_http = http_client is None
        self._sleep = sleep
        self._token: _AccessToken | None = None

    async def __aenter__(self) -> HealthMarkClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the internally managed HTTP connection pool."""
        if self._owns_http:
            await self._http.aclose()

    async def _send_with_retries(
        self, method: str, url: str, *, idempotent: bool = False, **kwargs: Any
    ) -> httpx.Response:
        # Only reads (and calls the code marks idempotent) are resent: a POST that got a 5xx
        # may already have been applied, so resending it could create a second record.
        can_retry = idempotent or method.upper() in SAFE_RETRY_METHODS
        max_attempts = self.settings.max_attempts if can_retry else 1
        response: httpx.Response | None = None
        for attempt in range(max_attempts):
            response = await self._http.request(method, url, **kwargs)
            retryable = response.status_code == 429 or response.status_code >= 500
            if not retryable or attempt == max_attempts - 1:
                return response

            delay = min(
                self.settings.backoff_base_seconds * (2**attempt),
                self.settings.max_backoff_seconds,
            )
            retry_after = response.headers.get("Retry-After")
            if retry_after:
                try:
                    delay = min(float(retry_after), self.settings.max_backoff_seconds)
                except ValueError:
                    pass
            await response.aclose()
            await self._sleep(delay)

        if response is None:  # pragma: no cover - the configured attempt count is always positive
            raise HealthMarkAPIError("request was not attempted")
        return response

    async def _access_token(self) -> _AccessToken:
        now = time.monotonic()
        if self._token and self._token.expires_at - 30 > now:
            return self._token

        form = {"grant_type": "client_credentials"}
        kwargs: dict[str, Any] = {
            "data": form,
            "headers": {"Accept": "application/json"},
        }
        if self.settings.token_auth_method == BASIC_AUTH:
            kwargs["auth"] = httpx.BasicAuth(self.settings.client_id, self.settings.client_secret)
        else:
            form.update(
                {
                    "client_id": self.settings.client_id,
                    "client_secret": self.settings.client_secret,
                }
            )

        # The token request only issues a temporary token and changes no records: safe to resend.
        # Its transport failures are tagged as token errors so they are never mistaken for a
        # Task POST that may have created a request.
        try:
            response = await self._send_with_retries(
                "POST", str(self.settings.token_url), idempotent=True, **kwargs
            )
        except httpx.TimeoutException:
            raise HealthMarkAPIError(
                "OAuth token request timed out", token_request=True, timed_out=True
            ) from None
        except httpx.HTTPError as exc:
            raise HealthMarkAPIError(
                f"OAuth token request failed ({type(exc).__name__})", token_request=True
            ) from None
        if response.is_error:
            raise HealthMarkAPIError(
                _vendor_error_message(response),
                status_code=response.status_code,
                token_request=True,
            )

        try:
            payload = response.json()
        except ValueError:
            raise HealthMarkAPIError(
                "OAuth token response was not JSON", token_request=True
            ) from None
        if not isinstance(payload, dict) or not payload.get("access_token"):
            raise HealthMarkAPIError(
                "OAuth token response did not include access_token", token_request=True
            )
        if not payload.get("token_type"):
            raise HealthMarkAPIError(
                "OAuth token response did not include token_type; the vendor's "
                "Authorization header format is not documented",
                token_request=True,
            )

        try:
            expires_in = max(1, int(payload.get("expires_in", 3600)))
        except (TypeError, ValueError):
            raise HealthMarkAPIError(
                "OAuth token response included an invalid expires_in", token_request=True
            ) from None

        self._token = _AccessToken(
            value=str(payload["access_token"]),
            token_type=str(payload["token_type"]),
            expires_at=now + expires_in,
        )
        return self._token

    async def request_json(
        self,
        method: str,
        path_or_url: str,
        *,
        params: Mapping[str, str] | None = None,
        json_body: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Send an authenticated request and return its JSON object response."""
        token = await self._access_token()
        url = urljoin(f"{str(self.settings.base_url).rstrip('/')}/", path_or_url.lstrip("/"))
        headers = {
            "Accept": "application/json",
            "Authorization": f"{token.token_type} {token.value}",
        }
        response = await self._send_with_retries(
            method,
            url,
            params=params,
            json=json_body,
            headers=headers,
        )
        if response.is_error:
            raise HealthMarkAPIError(
                _vendor_error_message(response),
                status_code=response.status_code,
                method=method.upper(),
            )

        try:
            payload = response.json()
        except ValueError:
            raise HealthMarkAPIError(
                "HealthMark returned a successful response that was not JSON",
                status_code=response.status_code,
                method=method.upper(),
            ) from None
        if not isinstance(payload, dict):
            raise HealthMarkAPIError(
                "HealthMark returned JSON that was not an object",
                status_code=response.status_code,
                method=method.upper(),
            )
        return payload

    async def get_task(self, task_id: str) -> dict[str, Any]:
        """Fetch one FHIR Task by its HealthMark identifier."""
        task_id = task_id.strip()
        if not task_id:
            raise ValueError("task_id must not be empty")
        return await self.request_json("GET", f"/roi/task/{quote(task_id, safe='')}")

    async def post_task(self, task: Mapping[str, Any]) -> dict[str, Any]:
        """Submit one FHIR Task to HealthMark."""
        return await self.request_json("POST", "/roi/task", json_body=task)

    async def paginate_bundle(
        self,
        path: str,
        *,
        params: Mapping[str, str] | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        """Collect FHIR Bundle resources by following vendor-supplied next links."""
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")

        first_url = urljoin(f"{str(self.settings.base_url).rstrip('/')}/", path.lstrip("/"))
        expected = urlsplit(first_url)
        next_target: str | None = path
        next_params = params
        resources: list[dict[str, Any]] = []
        pages_fetched = 0
        total: int | None = None
        has_more = False
        seen: set[str] = set()

        while next_target and len(resources) < limit:
            absolute = urljoin(f"{str(self.settings.base_url).rstrip('/')}/", next_target)
            parsed = urlsplit(absolute)
            if (
                parsed.scheme != expected.scheme
                or parsed.netloc != expected.netloc
                or parsed.path != expected.path
            ):
                raise HealthMarkAPIError(
                    "HealthMark pagination link changed host or documented collection path"
                )
            if absolute in seen:
                raise HealthMarkAPIError("HealthMark pagination returned a repeated next link")
            seen.add(absolute)

            bundle = await self.request_json("GET", absolute, params=next_params)
            next_params = None
            pages_fetched += 1
            if bundle.get("resourceType") != "Bundle":
                raise HealthMarkAPIError("HealthMark collection response was not a FHIR Bundle")
            if total is None and isinstance(bundle.get("total"), int):
                total = bundle["total"]

            entries = bundle.get("entry", [])
            if entries is None:
                entries = []
            if not isinstance(entries, list):
                raise HealthMarkAPIError("HealthMark FHIR Bundle entry was not an array")

            available: list[dict[str, Any]] = []
            for entry in entries:
                if isinstance(entry, dict) and isinstance(entry.get("resource"), dict):
                    available.append(entry["resource"])
            remaining = limit - len(resources)
            resources.extend(available[:remaining])

            vendor_next: str | None = None
            links = bundle.get("link", [])
            if isinstance(links, list):
                for link in links:
                    if (
                        isinstance(link, dict)
                        and link.get("relation") == "next"
                        and isinstance(link.get("url"), str)
                    ):
                        vendor_next = link["url"]
                        break
            has_more = (
                len(available) > remaining
                or vendor_next is not None
                or (total is not None and total > len(resources))
            )
            next_target = vendor_next

        return {
            "resources": resources,
            "pagination": {
                "limit": limit,
                "returned": len(resources),
                "pages_fetched": pages_fetched,
                "total": total,
                "has_more": has_more,
            },
        }

    async def list_tasks(self, *, limit: int = 25) -> dict[str, Any]:
        """List FHIR Tasks without undocumented filter or page-size parameters."""
        return await self.paginate_bundle("/roi/task", limit=limit)

    async def search_organizations(
        self, *, filters: Mapping[str, str], limit: int = 25
    ) -> dict[str, Any]:
        """Search FHIR Organizations with documented HealthMark parameters."""
        return await self.paginate_bundle("/roi/organization", params=filters, limit=limit)
