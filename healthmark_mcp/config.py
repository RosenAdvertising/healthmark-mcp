"""Environment-based configuration for HealthMark Exchange."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import Final, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, ValidationError, field_validator

BASIC_AUTH: Final = "client_secret_basic"


class HealthMarkConfigurationError(ValueError):
    """Raised when required HealthMark environment configuration is invalid."""


class HealthMarkSettings(BaseModel):
    """Validated runtime settings loaded only from environment variables."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    client_id: str
    client_secret: str
    base_url: HttpUrl = HttpUrl("https://roiapi.healthmark-group.com")
    token_url: HttpUrl = HttpUrl("https://roiapiauth.healthmark-group.com/oauth2/token")
    token_auth_method: Literal["client_secret_basic", "client_secret_post"] = BASIC_AUTH
    max_attempts: int = Field(default=4, ge=1, le=10)
    backoff_base_seconds: float = Field(default=0.5, ge=0)
    max_backoff_seconds: float = Field(default=8.0, ge=0)

    @field_validator("base_url", "token_url", mode="before")
    @classmethod
    def validate_endpoint(cls, value: object) -> object:
        """Reject missing hosts and empty userinfo before HttpUrl normalizes them."""
        raw = str(value)
        message = "must use https with a host and no userinfo, query or fragment"
        # Check the original delimiters too, since urlsplit drops empty queries and fragments.
        try:
            parsed = urlsplit(raw)
            port = parsed.port
        except ValueError:
            raise ValueError(message) from None
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.netloc.endswith(":")
            or port == 0
            or re.search(r"[\s\x00-\x1f\x7f\\?#]", raw)
        ):
            raise ValueError(message)
        return value

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> HealthMarkSettings:
        """Load and validate settings from HealthMark environment variables."""
        values = os.environ if environ is None else environ
        required = ("HEALTHMARK_CLIENT_ID", "HEALTHMARK_CLIENT_SECRET")
        missing = [name for name in required if not values.get(name, "").strip()]
        if missing:
            joined = ", ".join(missing)
            raise HealthMarkConfigurationError(
                f"Missing required environment variable(s): {joined}. "
                "Set them using the test M2M credentials supplied by HealthMark support."
            )

        fields = ("client_id", "client_secret", "base_url", "token_url", "token_auth_method")
        data = {
            field: values[key].strip()
            for field in fields
            if (key := f"HEALTHMARK_{field.upper()}") in values
        }
        try:
            return cls.model_validate(data)
        except ValidationError as exc:
            invalid_fields = ", ".join(
                f"HEALTHMARK_{str(error['loc'][0]).upper()}" for error in exc.errors()
            )
            raise HealthMarkConfigurationError(
                f"Invalid HealthMark environment configuration ({invalid_fields}): {exc}"
            ) from None
