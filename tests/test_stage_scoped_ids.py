"""Tests for entity and device IDs that keep prod and alpha/dev entries apart.

The same device can be registered in several backend stages, for example an H2N that was moved
from the prod backend to the dev backend keeps its device ID. Without stage-scoped IDs the entry
that loads second would lose all entities of that device to a unique ID collision.
"""

from __future__ import annotations

import asyncio
import inspect
import tempfile
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.config_entries import ConfigEntries, ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.helpers import aiohttp_client
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

import custom_components.eos_sauna as integration
from custom_components.eos_sauna import config_flow, sensor
from custom_components.eos_sauna.const import CONF_STAGE, DOMAIN
from custom_components.eos_sauna.coordinator import EosDataUpdateCoordinator
from custom_components.eos_sauna.registry_ids import async_move_registry_ids

# Home Assistant 2026.12 and later give every device exactly one config entry, so two entries
# never share a device there.
SINGLE_ENTRY_DEVICES = hasattr(dr.DeviceEntry, "config_entry_id")


def _sensor_entities(monkeypatch: pytest.MonkeyPatch, stage: str | None) -> list[Any]:
    """Create the sensor entities of one controller for an entry of the given stage."""
    monkeypatch.setattr(DataUpdateCoordinator, "__init__", lambda self, *args, **kwargs: None)
    monkeypatch.setattr(aiohttp_client, "async_get_clientsession", lambda hass: None)
    data: dict[str, Any] = {CONF_EMAIL: "user@example.invalid", CONF_PASSWORD: "secret"}
    if stage is not None:
        data[CONF_STAGE] = stage
    entry = SimpleNamespace(entry_id="entry-1", data=data, options={})
    coordinator = EosDataUpdateCoordinator(None, entry)  # type: ignore[arg-type]
    coordinator.devices = {"device-1": {"name": "device-1", "type": "EOS_H2N"}}
    hass = SimpleNamespace(data={DOMAIN: {"entry-1": coordinator}})
    added: list[Any] = []
    asyncio.run(sensor.async_setup_entry(hass, entry, added.extend))  # type: ignore[arg-type]
    return added


@pytest.mark.parametrize("stage", [None, "prod"])
def test_prod_entities_keep_their_ids(monkeypatch: pytest.MonkeyPatch, stage: str | None) -> None:
    entities = _sensor_entities(monkeypatch, stage)

    assert entities
    for entity in entities:
        assert entity.unique_id.startswith(f"{DOMAIN}_device-1_")
        assert entity.device_info["identifiers"] == {(DOMAIN, "device-1")}


@pytest.mark.parametrize("stage", ["alpha", "dev"])
def test_alpha_and_dev_entities_carry_the_stage(monkeypatch: pytest.MonkeyPatch, stage: str) -> None:
    entities = _sensor_entities(monkeypatch, stage)

    assert entities
    for entity in entities:
        assert entity.unique_id.startswith(f"{DOMAIN}_{stage}:device-1_")
        assert entity.device_info["identifiers"] == {(DOMAIN, f"{stage}:device-1")}


def _make_entry(hass: HomeAssistant, stage: str, minor_version: int = 1, version: int = 1) -> ConfigEntry:
    """Register a config entry with hass without setting it up."""
    params = inspect.signature(ConfigEntry.__init__).parameters
    kwargs: dict[str, Any] = {
        "domain": DOMAIN,
        "title": stage,
        "data": {CONF_EMAIL: "user@example.invalid", CONF_PASSWORD: "secret", CONF_STAGE: stage},
        "source": "user",
        "version": version,
        "minor_version": minor_version,
        "options": {},
        "unique_id": stage,
    }
    if "discovery_keys" in params:
        kwargs["discovery_keys"] = {}
    if "subentries_data" in params:
        kwargs["subentries_data"] = None
    entry = ConfigEntry(**kwargs)
    hass.config_entries._entries[entry.entry_id] = entry
    return entry


def _with_registries(scenario: Callable[[HomeAssistant], Awaitable[None]]) -> None:
    """Run a scenario against a Home Assistant instance with empty device and entity registries."""

    async def _run() -> None:
        with tempfile.TemporaryDirectory() as config_dir:
            hass = HomeAssistant(config_dir)
            hass.config_entries = ConfigEntries(hass, {})
            await hass.config_entries.async_initialize()
            for registry in (dr, er):
                if hasattr(registry, "async_setup"):
                    registry.async_setup(hass)
                await registry.async_load(hass, load_empty=True)
            try:
                await scenario(hass)
            finally:
                await hass.async_stop(force=True)

    asyncio.run(_run())


def test_migration_moves_dev_entities_and_devices_to_stage_ids() -> None:
    async def scenario(hass: HomeAssistant) -> None:
        entry = _make_entry(hass, "dev")
        devices, entities = dr.async_get(hass), er.async_get(hass)
        device = devices.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, "d1")})
        entity = entities.async_get_or_create(
            "sensor", DOMAIN, f"{DOMAIN}_d1_temperature", config_entry=entry, device_id=device.id
        )

        assert await integration.async_migrate_entry(hass, entry)

        migrated = entities.async_get(entity.entity_id)
        assert migrated is not None
        assert migrated.unique_id == f"{DOMAIN}_dev:d1_temperature"
        assert migrated.device_id == device.id
        moved_device = devices.async_get(device.id)
        assert moved_device is not None
        assert moved_device.identifiers == {(DOMAIN, "dev:d1")}
        assert entry.minor_version == 2

    _with_registries(scenario)


@pytest.mark.skipif(SINGLE_ENTRY_DEVICES, reason="devices are never shared on Home Assistant 2026.12 and later")
def test_migration_leaves_a_shared_device_to_the_prod_entry() -> None:
    async def scenario(hass: HomeAssistant) -> None:
        prod, dev = _make_entry(hass, "prod", minor_version=2), _make_entry(hass, "dev")
        devices, entities = dr.async_get(hass), er.async_get(hass)
        shared = devices.async_get_or_create(config_entry_id=prod.entry_id, identifiers={(DOMAIN, "s1")})
        devices.async_get_or_create(config_entry_id=dev.entry_id, identifiers={(DOMAIN, "s1")})
        prod_entity = entities.async_get_or_create(
            "sensor", DOMAIN, f"{DOMAIN}_s1_temperature", config_entry=prod, device_id=shared.id
        )
        dev_entity = entities.async_get_or_create(
            "sensor", DOMAIN, f"{DOMAIN}_s1_humidity", config_entry=dev, device_id=shared.id
        )

        assert await integration.async_migrate_entry(hass, dev)

        kept = entities.async_get(prod_entity.entity_id)
        assert kept is not None
        assert (kept.unique_id, kept.device_id) == (f"{DOMAIN}_s1_temperature", shared.id)
        moved = entities.async_get(dev_entity.entity_id)
        assert moved is not None, "the dev entity must survive the migration"
        assert moved.unique_id == f"{DOMAIN}_dev:s1_humidity"
        # Detached here; the next setup links it to the device of the dev stage.
        assert moved.device_id is None
        device = devices.async_get(shared.id)
        assert device is not None
        assert set(device.config_entries) == {prod.entry_id}
        assert device.identifiers == {(DOMAIN, "s1")}

        # The next setup registers the entity again with its dev device; it must keep its entity_id.
        dev_device = devices.async_get_or_create(config_entry_id=dev.entry_id, identifiers={(DOMAIN, "dev:s1")})
        assert dev_device.id != shared.id
        relinked = entities.async_get_or_create(
            "sensor", DOMAIN, f"{DOMAIN}_dev:s1_humidity", config_entry=dev, device_id=dev_device.id
        )
        assert (relinked.entity_id, relinked.device_id) == (dev_entity.entity_id, dev_device.id)

    _with_registries(scenario)


@pytest.mark.skipif(not SINGLE_ENTRY_DEVICES, reason="needs one device per config entry (Home Assistant 2026.12)")
def test_migration_renames_only_the_dev_copy_of_a_device() -> None:
    async def scenario(hass: HomeAssistant) -> None:
        prod, dev = _make_entry(hass, "prod", minor_version=2), _make_entry(hass, "dev")
        devices, entities = dr.async_get(hass), er.async_get(hass)
        prod_device = devices.async_get_or_create(config_entry_id=prod.entry_id, identifiers={(DOMAIN, "s1")})
        dev_device = devices.async_get_or_create(config_entry_id=dev.entry_id, identifiers={(DOMAIN, "s1")})
        assert prod_device.id != dev_device.id
        prod_entity = entities.async_get_or_create(
            "sensor", DOMAIN, f"{DOMAIN}_s1_temperature", config_entry=prod, device_id=prod_device.id
        )
        dev_entity = entities.async_get_or_create(
            "sensor", DOMAIN, f"{DOMAIN}_s1_humidity", config_entry=dev, device_id=dev_device.id
        )

        assert await integration.async_migrate_entry(hass, dev)

        kept = entities.async_get(prod_entity.entity_id)
        assert kept is not None
        assert (kept.unique_id, kept.device_id) == (f"{DOMAIN}_s1_temperature", prod_device.id)
        moved = entities.async_get(dev_entity.entity_id)
        assert moved is not None
        assert (moved.unique_id, moved.device_id) == (f"{DOMAIN}_dev:s1_humidity", dev_device.id)
        kept_device, moved_device = devices.async_get(prod_device.id), devices.async_get(dev_device.id)
        assert kept_device is not None
        assert moved_device is not None
        assert kept_device.identifiers == {(DOMAIN, "s1")}
        assert moved_device.identifiers == {(DOMAIN, "dev:s1")}

    _with_registries(scenario)


def test_migration_of_a_prod_entry_only_bumps_the_version() -> None:
    async def scenario(hass: HomeAssistant) -> None:
        entry = _make_entry(hass, "prod")
        devices, entities = dr.async_get(hass), er.async_get(hass)
        device = devices.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, "p1")})
        entity = entities.async_get_or_create(
            "sensor", DOMAIN, f"{DOMAIN}_p1_temperature", config_entry=entry, device_id=device.id
        )

        assert await integration.async_migrate_entry(hass, entry)

        unchanged = entities.async_get(entity.entity_id)
        assert unchanged is not None
        assert unchanged.unique_id == f"{DOMAIN}_p1_temperature"
        unchanged_device = devices.async_get(device.id)
        assert unchanged_device is not None
        assert unchanged_device.identifiers == {(DOMAIN, "p1")}
        assert entry.minor_version == 2

    _with_registries(scenario)


def test_new_entries_start_at_the_migrated_version() -> None:
    from custom_components.eos_sauna.config_flow import EosConfigFlow

    assert (EosConfigFlow.VERSION, EosConfigFlow.MINOR_VERSION) == (1, 2)


def test_migration_skips_an_id_that_is_already_taken() -> None:
    async def scenario(hass: HomeAssistant) -> None:
        entry = _make_entry(hass, "dev")
        entities = er.async_get(hass)
        old = entities.async_get_or_create("sensor", DOMAIN, f"{DOMAIN}_d1_temperature", config_entry=entry)
        entities.async_get_or_create("sensor", DOMAIN, f"{DOMAIN}_dev:d1_temperature", config_entry=entry)

        assert await integration.async_migrate_entry(hass, entry)

        skipped = entities.async_get(old.entity_id)
        assert skipped is not None
        assert skipped.unique_id == f"{DOMAIN}_d1_temperature"
        assert entry.minor_version == 2

    _with_registries(scenario)


def test_migration_refuses_an_entry_from_a_newer_major_version() -> None:
    async def scenario(hass: HomeAssistant) -> None:
        entry = _make_entry(hass, "dev", version=2)

        assert not await integration.async_migrate_entry(hass, entry)

    _with_registries(scenario)


@pytest.mark.parametrize(
    ("old_stage", "new_stage", "old_key", "new_key"),
    [("prod", "dev", "d1", "dev:d1"), ("dev", "prod", "dev:d1", "d1"), ("dev", "alpha", "dev:d1", "alpha:d1")],
)
def test_moving_between_stages_renames_ids(old_stage: str, new_stage: str, old_key: str, new_key: str) -> None:
    async def scenario(hass: HomeAssistant) -> None:
        entry = _make_entry(hass, old_stage, minor_version=2)
        devices, entities = dr.async_get(hass), er.async_get(hass)
        device = devices.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, old_key)})
        entity = entities.async_get_or_create(
            "sensor", DOMAIN, f"{DOMAIN}_{old_key}_temperature", config_entry=entry, device_id=device.id
        )

        async_move_registry_ids(hass, entry, old_stage, new_stage)
        async_move_registry_ids(hass, entry, old_stage, new_stage)  # a second run changes nothing

        moved = entities.async_get(entity.entity_id)
        assert moved is not None
        assert (moved.unique_id, moved.device_id) == (f"{DOMAIN}_{new_key}_temperature", device.id)
        moved_device = devices.async_get(device.id)
        assert moved_device is not None
        assert moved_device.identifiers == {(DOMAIN, new_key)}

    _with_registries(scenario)


def test_reconfiguring_the_stage_keeps_the_entities(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_errors(*args: Any, **kwargs: Any) -> dict[str, str]:
        return {}

    monkeypatch.setattr(config_flow, "_validate_credentials", no_errors)
    monkeypatch.setattr(
        config_flow.EosConfigFlow,
        "async_update_reload_and_abort",
        lambda self, entry, **kwargs: {"type": "abort", "reason": "reconfigure_successful"},
    )

    async def scenario(hass: HomeAssistant) -> None:
        entry = _make_entry(hass, "prod", minor_version=2)
        entities = er.async_get(hass)
        entity = entities.async_get_or_create("sensor", DOMAIN, f"{DOMAIN}_d1_temperature", config_entry=entry)
        flow = config_flow.EosConfigFlow()
        flow.hass = hass
        flow.handler = DOMAIN
        flow.context = {"source": "reconfigure", "entry_id": entry.entry_id}  # type: ignore[typeddict-item]

        await flow.async_step_reconfigure(
            {CONF_EMAIL: "user@example.invalid", CONF_PASSWORD: "secret", CONF_STAGE: "dev"}
        )

        moved = entities.async_get(entity.entity_id)
        assert moved is not None
        assert moved.unique_id == f"{DOMAIN}_dev:d1_temperature"

    _with_registries(scenario)
