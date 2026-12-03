"""Tests for which entities the sensor and binary_sensor platforms create per device type."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers import aiohttp_client
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from custom_components.eos_sauna import binary_sensor, sensor
from custom_components.eos_sauna.const import DOMAIN
from custom_components.eos_sauna.coordinator import EosDataUpdateCoordinator

ENTRY_ID = "entry-1"

CONTROLLER_SENSORS = [
    "EosDurationSensor",
    "EosDurationSensor",
    "EosHumiditySensor",
    "EosLastSessionDurationSensor",
    "EosSessionsThisWeekSensor",
    "EosTemperatureSensor",
    "EosTotalHoursSensor",
]

SetupEntry = Callable[[Any, Any, Callable[[Iterable[Any]], None]], Any]


@pytest.fixture
def entity_classes(monkeypatch: pytest.MonkeyPatch) -> Callable[[SetupEntry, str], list[str]]:
    """Run a platform's async_setup_entry for one device and return the created entity class names."""
    monkeypatch.setattr(DataUpdateCoordinator, "__init__", lambda self, *args, **kwargs: None)
    monkeypatch.setattr(aiohttp_client, "async_get_clientsession", lambda hass: None)

    def _run(setup_entry: SetupEntry, device_type: str) -> list[str]:
        entry = SimpleNamespace(
            entry_id=ENTRY_ID,
            data={CONF_EMAIL: "user@example.invalid", CONF_PASSWORD: "secret"},
            options={},
        )
        coordinator = EosDataUpdateCoordinator(None, entry)  # type: ignore[arg-type]
        coordinator.devices = {"device-1": {"name": "device-1", "type": device_type}}
        hass = SimpleNamespace(data={DOMAIN: {ENTRY_ID: coordinator}})

        added: list[Any] = []
        asyncio.run(setup_entry(hass, entry, added.extend))
        return sorted(type(entity).__name__ for entity in added)

    return _run


@pytest.mark.parametrize("device_type", ["EOS_Command", "EOS_H2N", "EOS_Dongle"])
def test_controllers_get_the_controller_sensors(
    entity_classes: Callable[[SetupEntry, str], list[str]], device_type: str
) -> None:
    assert entity_classes(sensor.async_setup_entry, device_type) == CONTROLLER_SENSORS


def test_sauna_sensor_gets_its_own_sensors(entity_classes: Callable[[SetupEntry, str], list[str]]) -> None:
    assert entity_classes(sensor.async_setup_entry, "SaunaSensor") == [
        "EosHumiditySensor",
        "EosSensorLastSeen",
        "EosSensorRssi",
        "EosSensorStatus",
        "EosSensorTargetTemperature",
        "EosTemperatureSensor",
    ]


@pytest.mark.parametrize("device_type", ["EOS_Command", "EOS_H2N", "EOS_Dongle"])
def test_controllers_get_connectivity_and_steamer(
    entity_classes: Callable[[SetupEntry, str], list[str]], device_type: str
) -> None:
    assert entity_classes(binary_sensor.async_setup_entry, device_type) == [
        "EosConnectivityBinarySensor",
        "EosSteamerBinarySensor",
    ]


def test_sauna_sensor_gets_connectivity_and_presence(entity_classes: Callable[[SetupEntry, str], list[str]]) -> None:
    assert entity_classes(binary_sensor.async_setup_entry, "SaunaSensor") == [
        "EosConnectivityBinarySensor",
        "EosPresenceBinarySensor",
    ]
