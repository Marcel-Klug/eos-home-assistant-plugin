"""Tests for how a failed EOS command reaches the user."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.climate import HVACMode
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import aiohttp_client
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from custom_components.eos_sauna.api import EosAPIError, EosAuthenticationError
from custom_components.eos_sauna.climate import EosClimate
from custom_components.eos_sauna.const import DOMAIN
from custom_components.eos_sauna.coordinator import EosDataUpdateCoordinator
from custom_components.eos_sauna.fan import EosFan
from custom_components.eos_sauna.light import EosLight

DEVICE_ID = "device-1"
INTEGRATION_DIR = Path(__file__).parents[1] / "custom_components" / "eos_sauna"
SEND_FAILED = EosAPIError(
    'http_500: {"error":"Internal server error","message":"Failed to send command"}',
    status=500,
    reason="HTTP 500: Failed to send command",
)

# (entity class, coroutine that runs the action, API method the action calls)
Action = Callable[[Any], Awaitable[None]]
ACTIONS: dict[str, tuple[type, Action, str]] = {
    "light_on": (EosLight, lambda e: e.async_turn_on(), "set_light_state"),
    "light_off": (EosLight, lambda e: e.async_turn_off(), "set_light_state"),
    "fan_on": (EosFan, lambda e: e.async_turn_on(), "set_fan_state"),
    "fan_off": (EosFan, lambda e: e.async_turn_off(), "set_fan_state"),
    "sauna_on": (EosClimate, lambda e: e.async_set_hvac_mode(HVACMode.HEAT), "set_sauna_state"),
    "preset": (EosClimate, lambda e: e.async_set_preset_mode("Evening"), "set_profile"),
    "temperature": (EosClimate, lambda e: e.async_set_temperature(temperature=85), "set_target"),
    "humidity": (EosClimate, lambda e: e.async_set_humidity(30), "set_target"),
}


@pytest.fixture
def coordinator(monkeypatch: pytest.MonkeyPatch) -> EosDataUpdateCoordinator:
    """Coordinator for an EOS_Command running program slot 1 with the light off."""
    monkeypatch.setattr(DataUpdateCoordinator, "__init__", lambda self, *args, **kwargs: None)
    monkeypatch.setattr(aiohttp_client, "async_get_clientsession", lambda hass: None)

    entry = SimpleNamespace(data={CONF_EMAIL: "user@example.invalid", CONF_PASSWORD: "secret"}, options={})
    coordinator = EosDataUpdateCoordinator(None, entry)  # type: ignore[arg-type]
    coordinator.async_set_updated_data = lambda data: None  # type: ignore[method-assign]
    coordinator.devices = {DEVICE_ID: {"name": DEVICE_ID, "type": "EOS_Command"}}
    coordinator.device_states = {
        DEVICE_ID: {
            "state": {
                "activeProfile": 1,
                "targetTemp": 80,
                "light": {"on": 0},
                "profiles": {"1": {"name": "Evening", "targetTemp": 80, "targetHum": 20}},
            }
        }
    }
    return coordinator


def _run_failing(coordinator: EosDataUpdateCoordinator, action: str, error: Exception) -> HomeAssistantError:
    entity_class, run, api_method = ACTIONS[action]
    setattr(coordinator.api, api_method, AsyncMock(side_effect=error))
    entity = entity_class(coordinator, DEVICE_ID, coordinator.devices[DEVICE_ID])

    with pytest.raises(HomeAssistantError) as exc_info:
        asyncio.run(run(entity))
    return exc_info.value


@pytest.mark.parametrize("action", ACTIONS)
def test_backend_server_error_is_reported_as_translated_cloud_error(
    coordinator: EosDataUpdateCoordinator, action: str
) -> None:
    err = _run_failing(coordinator, action, SEND_FAILED)

    assert err.translation_domain == DOMAIN
    assert err.translation_key == "cloud_error"
    assert err.translation_placeholders == {"reason": "HTTP 500: Failed to send command"}


def test_offline_device_reports_the_backend_reason(coordinator: EosDataUpdateCoordinator) -> None:
    offline = EosAPIError("http_504: ...", status=504, reason="HTTP 504: Device unavailable")

    err = _run_failing(coordinator, "light_on", offline)

    assert err.translation_key == "cloud_error"
    assert err.translation_placeholders == {"reason": "HTTP 504: Device unavailable"}


@pytest.mark.parametrize(
    "error",
    [EosAPIError("network_error"), TimeoutError()],
    ids=["network_error", "timeout"],
)
def test_unreachable_cloud_is_reported_as_cloud_error(coordinator: EosDataUpdateCoordinator, error: Exception) -> None:
    err = _run_failing(coordinator, "light_on", error)

    assert err.translation_key == "cloud_error"


@pytest.mark.parametrize(
    "error",
    [
        EosAPIError("http_400: ...", status=400, reason="HTTP 400: Missing deviceId or command type"),
        EosAuthenticationError("invalid_auth"),
    ],
    ids=["bad_request", "invalid_auth"],
)
def test_rejected_command_is_not_reported_as_cloud_error(
    coordinator: EosDataUpdateCoordinator, error: Exception
) -> None:
    # "Try again later" would be wrong advice for a request the backend will never accept.
    err = _run_failing(coordinator, "light_on", error)

    assert err.translation_key == "command_failed"


def test_failed_command_leaves_the_cached_state_unchanged(coordinator: EosDataUpdateCoordinator) -> None:
    _run_failing(coordinator, "light_on", SEND_FAILED)

    assert coordinator.light_reports_on(DEVICE_ID) is False


def _exception_messages(path: Path) -> dict[str, str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return {key: value["message"] for key, value in data["exceptions"].items()}


@pytest.mark.parametrize(
    "path",
    [INTEGRATION_DIR / "strings.json", *sorted((INTEGRATION_DIR / "translations").glob("*.json"))],
    ids=lambda path: path.name,
)
def test_every_language_has_the_exception_messages_with_their_placeholders(path: Path) -> None:
    reference = _exception_messages(INTEGRATION_DIR / "strings.json")
    messages = _exception_messages(path)

    assert {"cloud_error", "command_failed", "no_active_profile"} <= reference.keys()
    assert messages.keys() == reference.keys()
    for key, message in messages.items():
        assert re.findall(r"{\w+}", message) == re.findall(r"{\w+}", reference[key]), key
