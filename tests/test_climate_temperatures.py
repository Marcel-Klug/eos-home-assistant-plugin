"""Tests for the temperatures the climate entity reports, on Home Assistant before and after 2026.12."""

from __future__ import annotations

import importlib
import logging
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.components.climate import ClimateEntity
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, UnitOfTemperature
from homeassistant.helpers import aiohttp_client
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from custom_components.eos_sauna import climate as climate_module
from custom_components.eos_sauna.climate import EosClimate
from custom_components.eos_sauna.coordinator import EosDataUpdateCoordinator

DEVICE_ID = "device-1"

# Home Assistant 2026.12 renamed the temperature members to native_* and deprecated the old names.
NATIVE_API = hasattr(ClimateEntity, "native_current_temperature")


def _read(entity: EosClimate, name: str) -> Any:
    """Read a temperature member under the name the installed Home Assistant uses."""
    return getattr(entity, f"native_{name}" if NATIVE_API else name)


@pytest.fixture
def climate(monkeypatch: pytest.MonkeyPatch) -> EosClimate:
    """Climate entity of a sauna at 72.5 °C running program slot 1 (80 °C)."""
    monkeypatch.setattr(DataUpdateCoordinator, "__init__", lambda self, *args, **kwargs: None)
    monkeypatch.setattr(aiohttp_client, "async_get_clientsession", lambda hass: None)

    entry = SimpleNamespace(data={CONF_EMAIL: "user@example.invalid", CONF_PASSWORD: "secret"}, options={})
    coordinator = EosDataUpdateCoordinator(None, entry)  # type: ignore[arg-type]
    coordinator.devices = {DEVICE_ID: {"name": DEVICE_ID, "type": "EOS_Command"}}
    coordinator.device_states = {
        DEVICE_ID: {
            "state": {
                "activeProfile": 1,
                "targetTemp": 60,
                "profiles": {"1": {"name": "Evening", "targetTemp": 80, "targetHum": 20}},
            }
        }
    }
    coordinator.latest_data = {DEVICE_ID: {"data": {"temp": 72.5, "hum": 30}}}
    return EosClimate(coordinator, DEVICE_ID, coordinator.devices[DEVICE_ID])


def test_current_temperature_comes_from_telemetry(climate: EosClimate) -> None:
    assert _read(climate, "current_temperature") == 72.5


def test_target_temperature_comes_from_active_program(climate: EosClimate) -> None:
    assert _read(climate, "target_temperature") == 80


def test_temperatures_are_reported_in_celsius(climate: EosClimate) -> None:
    assert _read(climate, "temperature_unit") == UnitOfTemperature.CELSIUS


@pytest.mark.skipif(not NATIVE_API, reason="Home Assistant before 2026.12 has no native temperature API")
def test_loading_the_climate_platform_logs_no_deprecation(caplog: pytest.LogCaptureFixture) -> None:
    # Home Assistant warns when the climate class is created, so load the module again.
    with caplog.at_level(logging.WARNING):
        importlib.reload(climate_module)

    assert "provides the deprecated" not in caplog.text
