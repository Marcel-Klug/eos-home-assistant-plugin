"""Tests for which program slot (profileId) target writes are sent to."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import aiohttp_client
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from custom_components.eos_sauna.climate import EosClimate
from custom_components.eos_sauna.coordinator import EosDataUpdateCoordinator

DEVICE_ID = "device-1"

# Program slots as an EOS controller reports them (values taken from a real EOS_H2N shadow).
PROFILES: dict[str, dict[str, Any]] = {
    "0": {"name": "T1", "targetTemp": 90, "targetHum": 0},
    "1": {"name": "Profil home", "targetTemp": 40, "targetHum": 60},
    "2": {"name": "Profil 3", "targetTemp": 75, "targetHum": 0},
    "3": {"name": "Profil 4", "targetTemp": 60, "targetHum": 30},
}


def _state(**overrides: Any) -> dict[str, Any]:
    """Shadow state without activeProfile (what an EOS_H2N publishes) plus overrides."""
    return {"targetTemp": 95, "targetHum": 40, "profiles": PROFILES, **overrides}


Factory = Callable[[str, dict[str, Any]], tuple[EosDataUpdateCoordinator, EosClimate]]


@pytest.fixture
def make_climate(monkeypatch: pytest.MonkeyPatch) -> Factory:
    """Build a real coordinator + climate entity without a running Home Assistant."""
    monkeypatch.setattr(DataUpdateCoordinator, "__init__", lambda self, *args, **kwargs: None)
    monkeypatch.setattr(aiohttp_client, "async_get_clientsession", lambda hass: None)

    def _make(device_type: str, state: dict[str, Any]) -> tuple[EosDataUpdateCoordinator, EosClimate]:
        entry = SimpleNamespace(data={CONF_EMAIL: "user@example.invalid", CONF_PASSWORD: "secret"}, options={})
        coordinator = EosDataUpdateCoordinator(None, entry)  # type: ignore[arg-type]
        coordinator.async_set_updated_data = lambda data: None  # type: ignore[method-assign]
        coordinator.api.set_target = AsyncMock()  # type: ignore[method-assign]
        coordinator.api.set_profile = AsyncMock()  # type: ignore[method-assign]
        coordinator.devices = {DEVICE_ID: {"name": DEVICE_ID, "type": device_type}}
        coordinator.device_states = {DEVICE_ID: {"state": state}}
        return coordinator, EosClimate(coordinator, DEVICE_ID, coordinator.devices[DEVICE_ID])

    return _make


def _poll(coordinator: EosDataUpdateCoordinator, state: dict[str, Any]) -> None:
    """Replace cached device state the way a coordinator refresh does."""
    coordinator.device_states = {DEVICE_ID: {"state": state}}


def test_target_write_without_known_program_is_refused_before_calling_backend(make_climate: Factory) -> None:
    coordinator, climate = make_climate("EOS_H2N", _state())

    with pytest.raises(ServiceValidationError):
        asyncio.run(climate.async_set_temperature(temperature=80))

    coordinator.api.set_target.assert_not_awaited()  # type: ignore[attr-defined]


def test_humidity_write_without_known_program_is_refused_before_calling_backend(make_climate: Factory) -> None:
    coordinator, climate = make_climate("EOS_H2N", _state())

    with pytest.raises(ServiceValidationError):
        asyncio.run(climate.async_set_humidity(50))

    coordinator.api.set_target.assert_not_awaited()  # type: ignore[attr-defined]


def test_program_selected_in_ha_is_still_used_after_next_poll(make_climate: Factory) -> None:
    coordinator, climate = make_climate("EOS_H2N", _state())
    asyncio.run(climate.async_set_preset_mode("Profil 3"))

    _poll(coordinator, _state(targetTemp=75, targetHum=0))  # device now runs slot 2
    asyncio.run(climate.async_set_temperature(temperature=80))

    assert coordinator.api.set_target.await_args.kwargs["profile_index"] == 2  # type: ignore[attr-defined]


def test_program_switched_at_panel_invalidates_selection_made_in_ha(make_climate: Factory) -> None:
    coordinator, climate = make_climate("EOS_H2N", _state())
    asyncio.run(climate.async_set_preset_mode("Profil 3"))

    _poll(coordinator, _state(targetTemp=60, targetHum=30))  # someone picked "Profil 4" on the panel
    with pytest.raises(ServiceValidationError):
        asyncio.run(climate.async_set_temperature(temperature=80))

    coordinator.api.set_target.assert_not_awaited()  # type: ignore[attr-defined]


@pytest.mark.parametrize("device_type", ["EOS_Command", "EOS_Dongle"])
def test_reported_active_profile_is_used_as_is(make_climate: Factory, device_type: str) -> None:
    # Live target deliberately differs from slot 1: a reported activeProfile is trusted without checks.
    coordinator, climate = make_climate(device_type, _state(activeProfile=1, targetTemp=58))

    asyncio.run(climate.async_set_temperature(temperature=62))

    assert coordinator.api.set_target.await_args.kwargs["profile_index"] == 1  # type: ignore[attr-defined]


def test_reported_active_profile_wins_over_selection_made_in_ha(make_climate: Factory) -> None:
    coordinator, climate = make_climate("EOS_Command", _state(activeProfile=1))
    asyncio.run(climate.async_set_preset_mode("Profil 3"))

    _poll(coordinator, _state(activeProfile=0, targetTemp=90))  # panel switched to slot 0
    asyncio.run(climate.async_set_temperature(temperature=85))

    assert coordinator.api.set_target.await_args.kwargs["profile_index"] == 0  # type: ignore[attr-defined]
