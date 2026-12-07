"""Tests for how a coordinator refresh copes with a failing EOS backend."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers import aiohttp_client
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from custom_components.eos_sauna.api import EosAPIError
from custom_components.eos_sauna.coordinator import EosDataUpdateCoordinator

DEVICE_ID = "device-1"
DEVICE = {"name": DEVICE_ID, "type": "EOS_Command"}
STATE = {"state": {"displayName": "Sauna", "light": {"on": 1}}}
DEVICES_FAILED = EosAPIError(
    'http_500: {"error":"Internal server error","message":"Failed to fetch user\'s devices"}', status=500
)


@pytest.fixture
def coordinator(monkeypatch: pytest.MonkeyPatch) -> EosDataUpdateCoordinator:
    """Coordinator whose backend answers every call successfully until a test says otherwise."""
    monkeypatch.setattr(DataUpdateCoordinator, "__init__", lambda self, *args, **kwargs: None)
    monkeypatch.setattr(aiohttp_client, "async_get_clientsession", lambda hass: None)

    entry = SimpleNamespace(data={CONF_EMAIL: "user@example.invalid", CONF_PASSWORD: "secret"}, options={})
    coordinator = EosDataUpdateCoordinator(None, entry)  # type: ignore[arg-type]
    coordinator.api.get_devices = AsyncMock(return_value=[DEVICE])  # type: ignore[method-assign]
    coordinator.api.get_device_state = AsyncMock(return_value=STATE)  # type: ignore[method-assign]
    coordinator.api.get_latest_data = AsyncMock(return_value={"data": {"temp": 70}})  # type: ignore[method-assign]
    coordinator.sessions.refresh_session_counts_for_devices = AsyncMock()  # type: ignore[method-assign]
    return coordinator


def _refresh(coordinator: EosDataUpdateCoordinator) -> dict[str, Any]:
    return asyncio.run(coordinator._async_update_data())


def test_failed_device_list_keeps_known_devices_and_still_polls_their_state(
    coordinator: EosDataUpdateCoordinator,
) -> None:
    _refresh(coordinator)
    coordinator.api.get_devices.side_effect = DEVICES_FAILED  # type: ignore[attr-defined]
    coordinator.api.get_device_state.return_value = {"state": {"light": {"on": 0}}}  # type: ignore[attr-defined]

    data = _refresh(coordinator)

    assert DEVICE_ID in data["devices"]
    assert coordinator.light_reports_on(DEVICE_ID) is False


def test_failed_device_list_on_first_refresh_fails_the_update(coordinator: EosDataUpdateCoordinator) -> None:
    coordinator.api.get_devices.side_effect = DEVICES_FAILED  # type: ignore[attr-defined]

    with pytest.raises(UpdateFailed):
        _refresh(coordinator)


def test_failed_device_list_and_device_states_fails_the_update(coordinator: EosDataUpdateCoordinator) -> None:
    # Showing entities as available with empty state would report a running sauna as off.
    _refresh(coordinator)
    coordinator.api.get_devices.side_effect = DEVICES_FAILED  # type: ignore[attr-defined]
    coordinator.api.get_device_state.side_effect = EosAPIError("http_500: {}", status=500)  # type: ignore[attr-defined]

    with pytest.raises(UpdateFailed):
        _refresh(coordinator)
