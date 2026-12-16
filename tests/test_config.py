from __future__ import annotations

import pytest

from healthmark_mcp.config import HealthMarkConfigurationError, HealthMarkSettings


def test_settings_load_credentials_from_environment() -> None:
    method = "client_secret_post"
    settings = HealthMarkSettings.from_env(
        {
            "HEALTHMARK_CLIENT_ID": "client-id",
            "HEALTHMARK_CLIENT_SECRET": "test-client-secret",
            "HEALTHMARK_BASE_URL": "https://example.test",
            "HEALTHMARK_TOKEN_URL": "https://auth.example.test/oauth2/token",
            "HEALTHMARK_TOKEN_AUTH_METHOD": method,
        }
    )

    assert settings.client_id == "client-id"
    assert str(settings.base_url) == "https://example.test/"
    assert str(settings.token_url) == "https://auth.example.test/oauth2/token"
    assert settings.token_auth_method == method


def test_missing_credentials_name_every_environment_variable() -> None:
    with pytest.raises(HealthMarkConfigurationError) as exc_info:
        HealthMarkSettings.from_env({})

    message = str(exc_info.value)
    assert "HEALTHMARK_CLIENT_ID" in message
    assert "HEALTHMARK_CLIENT_SECRET" in message


@pytest.mark.parametrize("field", ["HEALTHMARK_BASE_URL", "HEALTHMARK_TOKEN_URL"])
@pytest.mark.parametrize(
    "url",
    [
        "http://example.test",
        "https://vendor.com@attacker.example",
        "https://user:pass@example.test",
        "https://@example.test",
        "https://:443",
        "https:///missing-host",
        "https://example.test?x=1",
        "https://example.test#section",
        "https://example.test?",
        "https://example.test#",
        "https://[broken",
        "https://example.test:65536",
        "https://bad host.test",
    ],
)
def test_rejects_invalid_endpoint(field: str, url: str) -> None:
    with pytest.raises(HealthMarkConfigurationError, match=field) as exc_info:
        HealthMarkSettings.from_env(
            {
                "HEALTHMARK_CLIENT_ID": "client-id",
                "HEALTHMARK_CLIENT_SECRET": "test-client-secret",
                field: url,
            }
        )

    assert url not in str(exc_info.value)
