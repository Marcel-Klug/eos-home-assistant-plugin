"""Tests for how the EOS API client reports failed requests."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import pytest

from custom_components.eos_sauna.api import EosAPI, EosAPIError

TARGET_URL = "https://example.invalid/prod/devices/target"
PROFILE_REQUIRED_BODY = '{"error":"Bad Request","message":"profileId query parameter is required for EOS devices"}'


class _FakeResponse:
    """Minimal stand-in for an aiohttp response used as an async context manager."""

    def __init__(self, status: int, body: str) -> None:
        self.status = status
        self.url = TARGET_URL
        self._body = body

    async def text(self) -> str:
        return self._body

    async def json(self) -> Any:
        return json.loads(self._body)

    async def __aenter__(self) -> _FakeResponse:
        return self

    async def __aexit__(self, *exc_info: object) -> bool:
        return False


class _FakeSession:
    """Hands out queued responses in order."""

    def __init__(self, *responses: _FakeResponse) -> None:
        self._responses = list(responses)

    def request(self, method: str, url: str, **kwargs: Any) -> _FakeResponse:
        return self._responses.pop(0)


def _api_with(monkeypatch: pytest.MonkeyPatch, *responses: _FakeResponse) -> EosAPI:
    api = EosAPI("user@example.invalid", "secret", session=_FakeSession(*responses))  # type: ignore[arg-type]

    async def _skip_auth() -> None:
        api._id_token = "token"

    monkeypatch.setattr(api, "_ensure_authenticated", _skip_auth)
    monkeypatch.setattr(api, "_authenticate", _skip_auth)
    return api


def test_failed_request_error_carries_status_and_backend_message(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _api_with(monkeypatch, _FakeResponse(400, PROFILE_REQUIRED_BODY))

    with pytest.raises(EosAPIError) as exc_info:
        asyncio.run(api._make_request("PATCH", TARGET_URL))

    assert exc_info.value.status == 400
    assert "profileId query parameter is required for EOS devices" in str(exc_info.value)


def test_failed_request_logs_method_url_and_body(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    api = _api_with(monkeypatch, _FakeResponse(500, '{"message":"Failed to send command"}'))

    with caplog.at_level(logging.WARNING), pytest.raises(EosAPIError):
        asyncio.run(api._make_request("POST", TARGET_URL))

    assert "POST" in caplog.text
    assert TARGET_URL in caplog.text
    assert "Failed to send command" in caplog.text


@pytest.mark.parametrize(
    ("status", "body", "reason"),
    [
        (
            500,
            '{"error":"Internal server error","message":"Failed to send command"}',
            "HTTP 500: Failed to send command",
        ),
        (504, '{"handled":false,"failureReason":"Device unavailable"}', "HTTP 504: Device unavailable"),
        (502, "Bad Gateway", "HTTP 502: Bad Gateway"),
        (503, "", "HTTP 503"),
    ],
    ids=["message", "failure_reason", "plain_text", "empty"],
)
def test_failed_request_error_has_a_short_reason_for_the_user(
    monkeypatch: pytest.MonkeyPatch, status: int, body: str, reason: str
) -> None:
    api = _api_with(monkeypatch, _FakeResponse(status, body))

    with pytest.raises(EosAPIError) as exc_info:
        asyncio.run(api._make_request("POST", TARGET_URL))

    assert exc_info.value.reason == reason


def test_failed_retry_after_401_carries_status_and_backend_message(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _api_with(
        monkeypatch,
        _FakeResponse(401, '{"message":"Unauthorized"}'),
        _FakeResponse(500, '{"message":"Failed to send command"}'),
    )

    with pytest.raises(EosAPIError) as exc_info:
        asyncio.run(api._make_request("POST", TARGET_URL))

    assert exc_info.value.status == 500
    assert "Failed to send command" in str(exc_info.value)
